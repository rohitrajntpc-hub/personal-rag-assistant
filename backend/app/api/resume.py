"""Authenticated resume parsing, formatting, and job keyword comparison."""

import re
from html import escape, unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from zipfile import BadZipFile

from docx.opc.exceptions import PackageNotFoundError
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from lxml.etree import XMLSyntaxError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.deps import get_current_user
from app.models import User
from app.services.extraction import extract_pages

router = APIRouter(prefix="/resume", tags=["resume intelligence"])


class ResumeParseResponse(BaseModel):
    success: bool
    extracted_text: str
    sections: dict[str, str]
    warnings: list[str]
    ats_estimate: float | None = None


class ResumeExperience(BaseModel):
    title: str = ""
    company: str = ""
    dates: str = ""
    bullets: list[str] | str = Field(default_factory=list)


class ResumeBuilderRequest(BaseModel):
    personal_info: dict[str, str]
    experience: list[ResumeExperience]
    education: list[dict[str, str]]
    skills: list[str]
    projects: list[dict[str, str]] = Field(default_factory=list)
    certifications: list[dict[str, str]] = Field(default_factory=list)
    job_description: str | None = None
    template: Literal["standard", "modern", "minimal", "executive"] = "standard"


class ResumeBuilderResponse(BaseModel):
    success: bool
    resume_content: str
    template_used: str
    ats_estimate: float | None
    gaps: list[str]
    suggestions: list[str]


class JobMatchRequest(BaseModel):
    job_description: str
    resume_content: str


class JobMatchResponse(BaseModel):
    success: bool
    match_percentage: float
    missing_skills: list[str]
    present_skills: list[str]
    suggestions: list[str]


class CoverLetterRequest(BaseModel):
    job_description: str
    user_info: dict[str, str]


class CoverLetterResponse(BaseModel):
    success: bool
    cover_letter: str
    template_used: str


class InterviewQuestionsRequest(BaseModel):
    job_description: str
    resume_summary: str
    count: int = Field(default=5, ge=1, le=10)


class InterviewQuestionsResponse(BaseModel):
    success: bool
    questions: list[str]


SECTION_NAMES = {
    "summary": "summary",
    "professional summary": "summary",
    "profile": "summary",
    "experience": "experience",
    "professional experience": "experience",
    "work experience": "experience",
    "education": "education",
    "skills": "skills",
    "technical skills": "skills",
    "projects": "projects",
    "certifications": "certifications",
}
TEMPLATE_STYLES = {
    "standard": "body{font-family:Arial,sans-serif}h2{border-bottom:1px solid #888}",
    "modern": "body{font-family:Arial,sans-serif}h1,h2{color:#155e75}h2{border-left:4px solid;padding-left:8px}",
    "minimal": "body{font-family:Arial,sans-serif}h2{font-size:1rem;margin-top:1.6rem}",
    "executive": "body{font-family:Georgia,serif}h1{text-align:center}h2{border-bottom:2px solid #334155}",
}
STOP_WORDS = frozenset(
    "and are but can for from have into job looking must our role that the their them they "
    "this who will with you your".split()
)
SUGGESTIONS = [
    "Use specific examples from your work to support relevant skills.",
    "Include measurable results where you can verify them.",
]


def _keywords(text: str) -> set[str]:
    return set(re.findall(r"(?<!\w)(?:c\+\+|c#|\.net|\w{2,})(?!\w)", text.casefold())) - STOP_WORDS


def _compare_keywords(resume_text: str, job: str) -> tuple[float, list[str], list[str]]:
    job_words = _keywords(job)
    present = job_words & _keywords(resume_text)
    score = round(100 * len(present) / len(job_words), 1) if job_words else 0.0
    return score, sorted(job_words - present), sorted(present)


def _require_job(job_description: str) -> str:
    if not job_description.strip():
        raise HTTPException(status_code=400, detail="Job description is required")
    return job_description.strip()


def _sections(extracted_text: str) -> dict[str, str]:
    content: dict[str, list[str]] = {key: [] for key in SECTION_NAMES.values()}
    current = "summary"
    for line in extracted_text.splitlines():
        heading = SECTION_NAMES.get(line.strip(" #:").casefold())
        if heading:
            current = heading
        elif line.strip():
            content[current].append(line)
    return {key: "\n".join(lines) for key, lines in content.items()}


async def _parse_file(file: UploadFile) -> ResumeParseResponse:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in {".pdf", ".docx"}:
        raise HTTPException(status_code=400, detail="Unsupported file type. Allowed: .pdf, .docx")

    limit = settings.max_upload_size_bytes
    size = 0
    with TemporaryDirectory(prefix="rag-resume-") as directory:
        path = Path(directory) / f"resume{ext}"
        with path.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail="Resume exceeds the maximum upload size")
                output.write(chunk)
        try:
            pages = await run_in_threadpool(extract_pages, path, ext)
        except (BadZipFile, KeyError, OSError, PackageNotFoundError, RuntimeError, ValueError, XMLSyntaxError) as exc:
            raise HTTPException(status_code=422, detail="Could not read the resume file") from exc

    extracted_text = "\n\n".join(page.text for page in pages)
    warnings = ["No readable text was found in the file."] if not extracted_text else []
    return ResumeParseResponse(
        success=True, extracted_text=extracted_text, sections=_sections(extracted_text), warnings=warnings
    )


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_resume(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    parsed = await _parse_file(file)
    return {"filename": file.filename, **parsed.model_dump()}


@router.post("/parse", response_model=ResumeParseResponse)
async def parse_resume(file: UploadFile = File(...), user: User = Depends(get_current_user)):
    return await _parse_file(file)


def _list(items: list[str]) -> str:
    entries = "".join(f"<li>{escape(item.strip())}</li>" for item in items if item.strip())
    return f"<ul>{entries}</ul>" if entries else ""


def _section(title: str, content: str) -> str:
    return f"<section><h2>{title}</h2>{content}</section>" if content else ""


def _render_resume(request: ResumeBuilderRequest) -> tuple[str, str]:
    personal = request.personal_info
    name = personal.get("name", "").strip()
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Name must be at least 2 characters")
    contact = personal.get("contact", "").strip()
    summary = personal.get("summary", "").strip()
    experience = []
    resume_text = [summary, *request.skills]
    for item in request.experience:
        bullets = re.split(r"[;\n]", item.bullets) if isinstance(item.bullets, str) else item.bullets
        description = " · ".join(value.strip() for value in (item.title, item.company, item.dates) if value.strip())
        if description:
            experience.append(f"<p><strong>{escape(description)}</strong></p>{_list(bullets)}")
            resume_text.extend([description, *bullets])
    sections = [
        _section("Summary", f"<p>{escape(summary)}</p>" if summary else ""),
        _section("Experience", "".join(experience)),
    ]
    for heading, entries, keys in (
        ("Education", request.education, ("degree", "institution", "graduation")),
        ("Projects", request.projects, ("title", "description")),
        ("Certifications", request.certifications, ("name", "title", "issuer", "date")),
    ):
        rows = [" · ".join(entry[key].strip() for key in keys if entry.get(key, "").strip()) for entry in entries]
        resume_text.extend(rows)
        sections.append(_section(heading, _list(rows)))
    sections.append(_section("Skills", _list(request.skills)))
    style = TEMPLATE_STYLES[request.template]
    contact_html = f"<p>{escape(contact)}</p>" if contact else ""
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{escape(name)}</title><style>body{{margin:2rem;color:#172033}}"
        "p{white-space:pre-wrap}h2{font-size:1.2rem;margin-bottom:.5rem}"
        f"{style}</style></head><body><h1>{escape(name)}</h1>{contact_html}"
        f"{''.join(sections)}</body></html>"
    )
    return html, "\n".join(resume_text)


@router.post("/builder", response_model=ResumeBuilderResponse)
async def build_resume(request: ResumeBuilderRequest, user: User = Depends(get_current_user)):
    html, resume_text = _render_resume(request)
    score, gaps, _ = (
        _compare_keywords(resume_text, request.job_description)
        if request.job_description and _keywords(request.job_description)
        else (None, [], [])
    )
    return ResumeBuilderResponse(
        success=True, resume_content=html, template_used=request.template, ats_estimate=score,
        gaps=gaps, suggestions=SUGGESTIONS,
    )


@router.post("/match", response_model=JobMatchResponse)
async def match_job_description(request: JobMatchRequest, user: User = Depends(get_current_user)):
    job = _require_job(request.job_description)
    resume_text = re.sub(r"<style\b[^>]*>.*?</style>|<[^>]*>", " ", request.resume_content, flags=re.IGNORECASE | re.DOTALL)
    score, missing, present = _compare_keywords(unescape(resume_text), job)
    return JobMatchResponse(
        success=True, match_percentage=score, missing_skills=missing, present_skills=present,
        suggestions=SUGGESTIONS,
    )


@router.post("/cover-letter", response_model=CoverLetterResponse)
async def generate_cover_letter(request: CoverLetterRequest, user: User = Depends(get_current_user)):
    _require_job(request.job_description)
    info = request.user_info
    role = info.get("target_role", "").strip()
    opening = f"I am writing to apply for {role}." if role else (
        "I am writing to apply for the advertised position."
    )
    points = [info[key].strip() for key in ("key_point_1", "key_point_2", "key_point_3") if info.get(key, "").strip()]
    reason = info.get("reason", "").strip()
    paragraphs = [
        "Dear Hiring Manager,", opening, info.get("key_experience", "").strip(), reason,
        info.get("current_field", "").strip() and f"My background is in {info['current_field'].strip()}.",
        "\n".join(f"- {point}" for point in points), "Thank you for considering my application.",
        f"Sincerely,\n{info.get('name', '').strip()}".strip(),
    ]
    return CoverLetterResponse(
        success=True, cover_letter="\n\n".join(part for part in paragraphs if part), template_used="template-based"
    )


@router.post("/interview-questions", response_model=InterviewQuestionsResponse)
async def generate_interview_questions(request: InterviewQuestionsRequest, user: User = Depends(get_current_user)):
    job = _require_job(request.job_description)
    topic = " ".join(job.split())[:140].rstrip()
    questions = [
        f"How does your experience prepare you for this opportunity? The posting starts with: “{topic}”",
        "Which accomplishment on your resume best demonstrates your fit for the role?",
        "Describe a challenging project and how you measured the outcome.",
        "Which responsibility in the posting would require the most learning?",
        "How have you handled competing deadlines or priorities?",
        "Tell me about a time feedback changed your approach.",
        "How would you plan your first month in this role?",
        "Describe a disagreement at work and how you addressed it.",
        "What trade-off did you make on a recent project, and what informed your decision?",
        "What would you ask the hiring team to clarify about the role?",
    ]
    if request.resume_summary.strip():
        summary = " ".join(request.resume_summary.split())[:140].rstrip()
        questions[1] = f"Can you give a concrete example that supports this experience: “{summary}”?"
    return InterviewQuestionsResponse(success=True, questions=questions[:request.count])

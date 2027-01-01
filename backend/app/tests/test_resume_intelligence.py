"""Resume Intelligence API tests covering all 6 endpoints."""

from io import BytesIO

import fitz
import pytest
from docx import Document
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


def _auth(user: dict) -> dict:
    return {"Authorization": f"Bearer {user['access_token']}"}


async def test_upload_resume(client: AsyncClient, user: dict):
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Worked on data ingestion and search APIs.")
        content = pdf.tobytes()
    resp = await client.post(
        "/api/resume/upload",
        files={"file": ("test_resume.pdf", content, "application/pdf")},
        headers=_auth(user),
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["success"] is True
    assert resp.json()["filename"] == "test_resume.pdf"
    assert "data ingestion" in resp.json()["extracted_text"]

    bad = await client.post(
        "/api/resume/upload",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
        headers=_auth(user),
    )
    assert bad.status_code == 400


async def test_parse_resume(client: AsyncClient, user: dict):
    doc = Document()
    doc.add_heading("Skills", level=1)
    doc.add_paragraph("Python and PostgreSQL")
    content = BytesIO()
    doc.save(content)
    resp = await client.post(
        "/api/resume/parse",
        files={"file": ("test_resume.docx", content.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        headers=_auth(user),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    assert data["sections"]["skills"] == "Python and PostgreSQL"
    assert data["warnings"] == []

    invalid = await client.post(
        "/api/resume/parse", files={"file": ("broken.docx", b"invalid")}, headers=_auth(user)
    )
    assert invalid.status_code == 422


async def test_builder_resume(client: AsyncClient, user: dict):
    resp = await client.post(
        "/api/resume/builder",
        json={
            "personal_info": {"name": "Test <User>", "contact": "test@example.com", "summary": "Software Engineer with 5 years experience"},
            "experience": [{"title": "Software Engineer", "company": "Test Corp", "dates": "2019-2024", "bullets": "Built APIs; Wrote tests"}],
            "education": [{"degree": "B.S. Computer Science", "institution": "Test University"}],
            "skills": ["Python", "FastAPI", "PostgreSQL"],
            "template": "modern",
            "job_description": "Looking for someone with Python and API experience",
        },
        headers=_auth(user),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "success" in data
    assert "Test &lt;User&gt;" in data["resume_content"]
    assert "<li>Built APIs</li><li>Wrote tests</li>" in data["resume_content"]
    assert data["template_used"] == "modern"
    assert 0 < data["ats_estimate"] < 100


async def test_match_resume(client: AsyncClient, user: dict):
    resp = await client.post(
        "/api/resume/match",
        json={
            "resume_content": "Software Engineer with 5 years experience building APIs and writing tests. Proficient in Python, FastAPI, and PostgreSQL.",
            "job_description": "We are looking for a Software Engineer with Python experience, API development skills, and test writing abilities.",
        },
        headers=_auth(user),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "success" in data
    assert "match_percentage" in data
    assert "missing_skills" in data
    assert "present_skills" in data


async def test_cover_letter(client: AsyncClient, user: dict):
    resp = await client.post(
        "/api/resume/cover-letter",
        json={
            "job_description": "We are looking for a Software Engineer with Python experience and API development skills.",
            "user_info": {
                "name": "Test User",
                "target_role": "Software Engineer",
                "current_field": "Software Engineering",
                "key_experience": "5 years of building APIs and services",
                "key_point_1": "Built REST APIs with FastAPI",
                "key_point_2": "Wrote comprehensive test suites",
                "key_point_3": "Deployed applications on PostgreSQL",
            },
        },
        headers=_auth(user),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "success" in data
    assert "cover_letter" in data
    assert "template_used" in data


async def test_interview_questions(client: AsyncClient, user: dict):
    resp = await client.post(
        "/api/resume/interview-questions",
        json={
            "job_description": "We are looking for a Software Engineer with Python experience, API development skills, and test writing abilities.",
            "resume_summary": "Software Engineer with 5 years experience building APIs and writing tests. Proficient in Python, FastAPI, and PostgreSQL.",
            "count": 10,
        },
        headers=_auth(user),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "success" in data
    assert "questions" in data
    assert len(set(data["questions"])) == 10
    assert any("building APIs and writing tests" in question for question in data["questions"])

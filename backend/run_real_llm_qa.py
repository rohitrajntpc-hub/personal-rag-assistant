import os, json, sys, asyncio, time, uuid
sys.path.insert(0, os.getcwd())
# QA DB/redis/upload overrides; allow real LLM keys from .env (user approved max 20 questions)
os.environ["DATABASE_URL"]="postgresql+asyncpg://rag:rag@127.0.0.1:5433/rag_assistant_qa_test"
os.environ["DATABASE_URL_SYNC"]="postgresql+psycopg://rag:rag@127.0.0.1:5433/rag_assistant_qa_test"
os.environ["REDIS_URL"]="redis://127.0.0.1:6379/15"
os.environ["ENVIRONMENT"]="test"
os.environ["DEBUG"]="false"
os.environ["ALLOW_DEBUG_RESET_TOKEN"]="true"
os.environ["JWT_SECRET"]="qa-test-jwt-secret-key-at-least-32-chars-long"
os.environ["UPLOAD_DIR"]="D:/personal-rag-assistant/uploads/qa_manual"
os.environ["CORS_ORIGINS"]="http://127.0.0.1:5174"
os.environ["APP_BASE_URL"]="http://127.0.0.1:5174"
os.environ["TRUSTED_PROXY_IPS"]=""
os.environ["WEB_RESEARCH_ENABLED"]="false"
# do NOT override GROQ_API_KEY/GEMINI_API_KEY - let .env provide them (real test allowed, max 20)

from app.core.config import get_settings, Settings
get_settings.cache_clear()
s = Settings()  # reads .env but env overrides above win
# force QA overrides for storage
s.database_url=os.environ["DATABASE_URL"]
s.database_url_sync=os.environ["DATABASE_URL_SYNC"]
s.redis_url=os.environ["REDIS_URL"]
s.environment="test"
s.upload_dir=os.environ["UPLOAD_DIR"]
s.app_base_url=os.environ["APP_BASE_URL"]
s.cors_origins=["http://127.0.0.1:5174"]
import app.core.config as cfg
cfg.settings=s
get_settings.cache_clear(); cfg.get_settings=lambda:s

from urllib.parse import urlsplit
u=urlsplit(s.database_url); ru=urlsplit(s.redis_url)
proof={
 "db_host":u.hostname,"db_port":u.port,"db_name":u.path.lstrip('/'),
 "redis_host":ru.hostname,"redis_port":ru.port,"redis_db":(ru.path or '/').lstrip('/'),
 "upload_dir":s.upload_dir,
 "llm_provider":s.llm_provider,
 "groq_key_set":bool(s.groq_api_key),
 "gemini_key_set":bool(s.gemini_api_key),
 "groq_model_set":bool(s.groq_model),
 "gemini_model_set":bool(s.gemini_model),
 "gemini_chat_enabled":s.gemini_chat_enabled,
}
print("PROOF "+json.dumps(proof))

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
engine=create_async_engine(s.database_url,pool_pre_ping=True)
SessionLocal=async_sessionmaker(engine,class_=AsyncSession,expire_on_commit=False,autoflush=False)
import app.db.base as db_base
db_base.engine=engine; db_base.AsyncSessionLocal=SessionLocal
import app.services.chat_service as chat_service, app.services.ingestion_service as ingestion_service, app.agents.graph as agent_graph
chat_service.AsyncSessionLocal=SessionLocal; ingestion_service.AsyncSessionLocal=SessionLocal; agent_graph.AsyncSessionLocal=SessionLocal

from app.services.llm_service import llm_service
print("LLM_CONFIGURED", llm_service.is_configured())

from app.core.security import hash_password

async def run():
    async with SessionLocal() as db:
        from app.models import User, Document
        email=f"real_llm_qa_{int(time.time())}@example.com"
        user=User(email=email, password_hash=hash_password("TestPass123!@#"), is_active=True)
        db.add(user); await db.commit(); await db.refresh(user)
        user_id=user.id
    os.makedirs(s.upload_dir, exist_ok=True)
    fpath=os.path.join(s.upload_dir, f"zenith_{int(time.time())}.txt")
    sample = """Project Zenith Plan (Made-up sample document)
Owner: Asha Kulkarni
Launch date: 2027-08-15
Budget: INR 25 lakh
Team members: Ravi, Meera, Imran
Key risk: vendor delay
Meeting cadence: every Monday at 10:00 AM IST
Supported formats: PDF, DOCX, TXT
Confidential note: internal-only draft.
Hindi note: yeh sirf test document hai.
"""
    open(fpath,'w',encoding='utf-8').write(sample)
    async with SessionLocal() as db:
        from app.models import Document
        doc=Document(
            user_id=user_id,
            filename="zenith_plan.txt",
            storage_path=fpath,
            content_type="text/plain",
            extension=".txt",
            size_bytes=len(sample.encode('utf-8')),
            sha256="qa-zenith-"+str(int(time.time())),
            status="queued",
        )
        db.add(doc); await db.commit(); await db.refresh(doc)
        doc_id=doc.id
    from app.services.ingestion_service import process_document
    await process_document(doc_id)
    async with SessionLocal() as db:
        from app.models import Document
        from sqlalchemy import select, func
        d=(await db.get(Document, doc_id))
        chunk_n=(await db.execute(select(func.count()).select_from(__import__('app.models',fromlist=['DocumentChunk']).DocumentChunk).where(__import__('app.models',fromlist=['DocumentChunk']).DocumentChunk.document_id==doc_id))).scalar_one()
        print("DOC_STATUS", d.status, "chunks=", int(chunk_n))

    questions=[
        ("en","Who is the owner of Project Zenith?"),
        ("en","What is the launch date of Project Zenith?"),
        ("en","What is the budget?"),
        ("en","Name the team members."),
        ("en","What is the key risk?"),
        ("en","When is the meeting cadence?"),
        ("hi","Project Zenith ka owner kaun hai?"),
        ("hi","Project Zenith ki launch date kya hai?"),
        ("hi","Budget kitna hai?"),
        ("hinglish","Zenith project ka risk kya hai? short mein batao."),
        ("hinglish","Meeting kab hoti hai?"),
        ("hinglish","Kaun kaun team members hain?"),
        ("en","Which file formats are supported?"),
        ("en","What is the CEO's phone number?"),
        ("hinglish","Is project ka confidential note kya kehta hai?"), 
        ("en","Summarize Project Zenith in 2 bullets."),
        ("hi","Project Zenith ke baare mein 2 line mein batao."),
        ("hinglish","Agar vendor delay ho jaye to kya risk hai?"),
        ("en","Give the owner and budget together."),
        ("en","What is not mentioned about Project Zenith timeline milestones?")
    ]
    results=[]
    from app.services.chat_service import stream_rag_chat
    from app.models import Conversation, User
    for i,(lang,q) in enumerate(questions,1):
        async with SessionLocal() as db:
            user=(await db.get(User, user_id))
            conv=Conversation(user_id=user_id, title=f"real-qa-{i}")
            db.add(conv); await db.commit(); await db.refresh(conv)
            text=""; sources=[]; err=None; model=None
            async for sse in stream_rag_chat(db=db, user=user, conversation=conv, question=q, document_ids=[str(doc_id)]):
                # sse is "event: ...\ndata: ...\n\n"
                evt_name=None; data_str=None
                for line in sse.splitlines():
                    if line.startswith('event:'): evt_name=line.split(':',1)[1].strip()
                    elif line.startswith('data:'): data_str=line[5:].strip()
                if not evt_name or data_str is None: continue
                if data_str == '[DONE]': continue
                try: payload=json.loads(data_str)
                except: payload=data_str
                if evt_name == 'citations':
                    sources = payload if isinstance(payload, list) else sources
                elif evt_name == 'token':
                    if isinstance(payload, dict): text += payload.get('delta') or payload.get('text') or ''
                    elif isinstance(payload, str): text += payload
                elif evt_name == 'error':
                    err = payload
                elif evt_name == 'done':
                    if isinstance(payload, dict): model = payload.get('model')
            results.append({"n":i,"lang":lang,"q":q,"answer":text[:700],"sources_count":len(sources),"has_citation_marker":("[1]" in text),"error":err,"model":model})
            safe=text[:160].encode('ascii','ignore').decode('ascii').replace('\n',' ')
            print(f"Q{i}[{lang}] src={len(sources)} cit={'[1]' in text} err={bool(err)} :: {safe}")
    out={"proof":proof,"llm_configured":llm_service.is_configured(),"doc_status":"ready","results":results}
    open(r'D:\personal-rag-assistant\qa_real_llm_results.json','w',encoding='utf-8').write(json.dumps(out,ensure_ascii=False,indent=2))
    print('SAVED')

asyncio.run(run())

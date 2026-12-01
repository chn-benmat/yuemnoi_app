from app.application.harness import ChatHarness
from app.application.services.conversation_context import ContextLimits
from app.application.use_cases.process_chat_message_use_case import ProcessChatMessageUseCase
from app.core.config import settings
from app.infrastructure.cache.memory_cache_service import MemoryCacheService
from app.infrastructure.knowledge.file_knowledge_repository import FileKnowledgeRepository
from app.infrastructure.knowledge.skill_document_repository import SkillDocumentRepository
from app.infrastructure.llm.cascade_llm_service import CascadeLLMService
from app.infrastructure.llm.groq_client import GroqClient
from app.infrastructure.runtime.execution import RuntimeExecutionGuard
from app.infrastructure.search.tavily_client import TavilyClient
from app.infrastructure.supabase.supabase_repository import SupabaseRepository


class Container:
    """Dependency Injection container wiring ports to adapters."""

    def __init__(self):
        self.execution_guard = RuntimeExecutionGuard(settings.AI_RUNTIME_PATH, settings.INTERPRETATION_POLICY_PATH)
        runtime = self.execution_guard.runtime
        # Infrastructure
        self.cache_service = MemoryCacheService(default_ttl=settings.CACHE_TTL_SECONDS)
        self.item_repository = SupabaseRepository(cache_service=self.cache_service, runtime=runtime)
        self.knowledge_repository = FileKnowledgeRepository(settings.APP_KNOWLEDGE_PATH)
        self.search_service = TavilyClient(policy=runtime.search, cache=self.cache_service)
        self.groq_client = GroqClient()
        self.llm_service = CascadeLLMService(groq_client=self.groq_client)
        self._context_limits = ContextLimits(settings.INTENT_CONTEXT_MAX_MESSAGES,
                                             settings.INTENT_CONTEXT_MAX_CHARACTERS)
        self._presentation = self.execution_guard.policy.catalog_presentation.model_dump(mode="json")
        self.harness = self.build_harness()
        self.process_chat_message_use_case = ProcessChatMessageUseCase(
            harness=self.harness,
            stream_heartbeat_seconds=settings.CHAT_STREAM_HEARTBEAT_SECONDS,
            stream_chunk_characters=settings.CHAT_STREAM_CHUNK_CHARACTERS,
            execution_guard=self.execution_guard,
        )

    def build_harness(self) -> ChatHarness:
        # แยกเป็นเมธอดเพื่อให้ตัวรันประเมิน (evaluation/run_eval.py) สร้าง harness จาก dependency ชุดเดียวกันได้
        # persona/skill ฉบับ draft เปิดได้เฉพาะเมื่อ process env อนุญาต ตามกติกาเดียวกับ runtime
        self.skill_documents = SkillDocumentRepository.from_environment(settings.PERSONA_PATH, settings.SKILLS_DIR)
        # อ่านเอกสารทั้งหมดตอนประกอบ ไฟล์ draft หรือ digest ไม่ตรงจึงทำให้ service ไม่ start แทนการล้มกลาง request
        self.skill_documents.preload()
        runtime = self.execution_guard.runtime
        return ChatHarness(
            self.llm_service, self.item_repository, self.knowledge_repository, self.search_service,
            self.skill_documents, self._context_limits, presentation=self._presentation,
            max_items=settings.GUIDANCE_MAX_ITEMS, max_alternatives=settings.GUIDANCE_MAX_ALTERNATIVES,
            temperature=settings.GUIDANCE_TEMPERATURE,
            catalog_limit=runtime.retrieve.max_candidates, search_results=runtime.search.max_results,
            execution_guard=self.execution_guard, claim_check=settings.GUIDANCE_CLAIM_CHECK)

    async def start(self):
        await self.item_repository.start()
        await self.llm_service.start()

    async def aclose(self):
        try:
            await self.llm_service.aclose()
        finally:
            await self.item_repository.aclose()


container = Container()

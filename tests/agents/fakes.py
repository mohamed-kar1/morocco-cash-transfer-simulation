from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class FakeToolModel(BaseChatModel):
    """Faux modèle scripté (sans réseau) : renvoie des appels d'outils puis une réponse finale."""

    script: list = []  # liste de (nom_outil, args)
    seen: list = []
    step: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake-tool-model"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.step < len(self.script):
            name, args = self.script[self.step]
            msg = AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{self.step}", "type": "tool_call"}])
        else:
            last = messages[-1].content
            msg = AIMessage(content="FIN : " + (last if isinstance(last, str) else str(last))[:200])
        self.step += 1
        self.seen.append(messages[-1])
        return ChatResult(generations=[ChatGeneration(message=msg)])

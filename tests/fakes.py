from pipeline.llm import LLMResult


class FakeLLM:
    """Returns canned JSON and records every prompt it was shown."""

    def __init__(self, responses, served_model=None):
        self.responses = list(responses)
        self.prompts = []
        self.served_model = served_model

    def complete_json(self, *, model, system, user, schema, max_tokens=32000, cached_context=None):
        self.prompts.append({"model": model, "system": system, "user": user, "cached_context": cached_context})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        data = r(user) if callable(r) else r
        return LLMResult(data=data, served_model=self.served_model or model, request_id="req_fake")

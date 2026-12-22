"""AI Discovery: local proposal tools and owner-only public repository acquisition."""
from pathlib import Path
from apollo_ai_discovery import DiscoveryStore


class Module:
    def __init__(self, context=None):
        self.context = context or {}
        self.base = Path(self.context.get("base_dir") or ".").resolve()
        self.service = DiscoveryStore(self.base, validation=bool(self.context.get("validation")))

    def tools(self):
        return [
            {"name": "list_ai_candidates", "description": "List saved public AI candidate metadata and pinned clone/integration status. Does not browse or execute code.",
             "parameters": {"type": "object", "properties": {}}},
            {"name": "ai_candidate_status", "description": "Read the saved status of a named owner/repository; no external request.",
             "parameters": {"type": "object", "properties": {"repository": {"type": "string"}}, "required": ["repository"]}},
            {"name": "stage_search_suggestion", "description": "Suggest an open-source AI capability search for the owner to review in AI Discovery. Saves a local suggestion only; never sends it to the internet.",
             "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "purpose": {"type": "string"}}, "required": ["query", "purpose"]}},
        ]

    def summary(self, row):
        # No README, external description, or instructions are injected into the model.
        fields = ("name", "url", "license", "language", "stars", "status", "commit",
                  "foundry_project", "licence_file_present")
        return {key: row[key] for key in fields if key in row}

    def run(self, action, arguments):
        args = arguments or {}
        if action == "list_ai_candidates":
            return {"candidates": [self.summary(r) for r in self.service.list()[:40]],
                    "note": "Clones are inert; Foundry proposals are not active abilities."}
        if action == "ai_candidate_status":
            return self.summary(self.service.get(args["repository"]))
        if action == "stage_search_suggestion":
            return self.service.suggest(args["query"], args["purpose"])
        raise KeyError(action)

    def self_test(self):
        assert {tool["name"] for tool in self.tools()} == {
            "list_ai_candidates", "ai_candidate_status", "stage_search_suggestion"}
        return "Owner-only acquisition; model tools cannot browse, clone, execute or release."

    def build_ui(self, parent=None, ui_context=None):
        from apollo_ai_discovery_ui import DiscoveryPage
        context = ui_context or {}
        host = context.get("apollo_window")
        runtime = self.context.get("runtime")
        manager = context.get("module_manager") or getattr(runtime, "_manager", None)
        return DiscoveryPage(self.service, parent, manager=manager, host=host)

    def close(self):
        self.service.close()

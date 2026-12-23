"""Owner-operated offline NeuroMap learning app; no model-callable tools."""
from pathlib import Path


class Module:
    def __init__(self, context=None):
        self.context = context or {}
        self.base = Path(self.context.get("base_dir") or ".").resolve()
        self.source = Path(__file__).resolve().parent / "neuromap.html"

    def tools(self):
        return []

    def run(self, action, arguments):
        raise KeyError(action)

    def self_test(self):
        html = self.source.read_text(encoding="utf-8")
        assert "V1.3" in html and "selectArea" in html
        assert "Imported foundation assessment" not in html
        assert "let defaults={history:[],notes:{},memory:[]}" in html
        assert "mergeNeuroMapProfile" in html
        return "NeuroMap source and clean public profile verified; GUI is lazy-loaded."

    def build_ui(self, parent=None, ui_context=None):
        from apollo_neuromap_ui import build_neuromap
        return build_neuromap(self.base, self.source, parent)

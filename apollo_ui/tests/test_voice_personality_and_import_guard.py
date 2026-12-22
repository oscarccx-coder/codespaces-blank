from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]

main_source = (ROOT / "main.py").read_text(encoding="utf-8")
worker_source = (ROOT / "modules" / "voice_imprint_trainer" / "xtts_worker.py").read_text(encoding="utf-8")

ast.parse(main_source)
ast.parse(worker_source)

# Personality moved from an inline system prompt to a shared configurable
# policy; assert both real Chat routes use it and that the safety wording persists.
from apollo_personality import personality_instruction
workspace_source = (ROOT / "apollo_chat_workspace.py").read_text(encoding="utf-8")
assert "personality_instruction(" in main_source
assert "personality_instruction(" in workspace_source
for level in range(4):
    prompt = personality_instruction(level)
    assert "Drop humour entirely in medical" in prompt
    assert "Do not distort results" in prompt
    assert "Never mock personal vulnerabilities" in prompt
assert "dryly sarcastic engineering" in personality_instruction(2)
assert "Keep the response neutral" in personality_instruction(0)

for needle in [
    "if legacy is not None:",
    "same top-level TTS namespace",
    "Conflicting legacy TTS package detected",
    "Apollo Voice requires a clean maintained coqui-tts install",
]:
    assert needle in worker_source, needle

assert "if coqui is None and legacy is not None:" not in worker_source

print("Voice conflict guard and Apollo personality regression passed.")

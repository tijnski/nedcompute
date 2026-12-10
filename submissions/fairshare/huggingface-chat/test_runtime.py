import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from patch_upstream import PIN, apply
from runtime import metadata_valid, patch_digest, runtime_env

class RuntimeTests(unittest.TestCase):
    def test_key_file_stays_server_side_and_profile_is_fixed(self):
        with tempfile.TemporaryDirectory() as folder:
            key = Path(folder) / "key"
            key.write_text("test-only-key")
            key.chmod(0o600)
            with patch.dict(os.environ, {"OPENAI_API_KEY_FILE": str(key)}, clear=True):
                env = runtime_env()
            self.assertEqual(env["OPENAI_API_KEY"], "test-only-key")
            self.assertNotIn("OPENAI_API_KEY_FILE", env)
            self.assertEqual(env["USE_USER_TOKEN"], "false")
            self.assertEqual(env["ENABLE_CONFIG_MANAGER"], "false")
            self.assertEqual(env["LLM_SUMMARIZATION"], "false")
            self.assertEqual(env["ML_ASSISTANT_MODE"], "false")
            self.assertEqual(env["MCP_SERVERS"], "[]")
            self.assertTrue(all(value != "test-only-key" for name, value in env.items() if name.startswith("PUBLIC_")))
            key.chmod(0o644)
            with patch.dict(os.environ, {"OPENAI_API_KEY_FILE": str(key)}, clear=True):
                with self.assertRaises(RuntimeError):
                    runtime_env()

    def test_metadata_requires_the_exact_pin_base_and_patch(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            (source / "build").mkdir()
            (source / "build" / "index.js").write_text("")
            value = {"upstream_commit": PIN, "base": "/chat", "patch_sha256": patch_digest()}
            (source / "nedcompute-build.json").write_text(json.dumps(value))
            self.assertEqual(metadata_valid(source), value)
            for name in ("upstream_commit", "base", "patch_sha256"):
                changed = dict(value)
                changed[name] = "incorrect"
                (source / "nedcompute-build.json").write_text(json.dumps(changed))
                with self.assertRaises(RuntimeError):
                    metadata_valid(source)

    @unittest.skipUnless((Path(__file__).parent / ".runtime" / "chat-ui" / ".git").exists(), "cached pinned source needed")
    def test_patch_is_idempotent_and_preserves_unrecognized_edits(self):
        source = Path(__file__).parent / ".runtime" / "chat-ui"
        changed = apply(source)
        before = {name: (source / name).read_bytes() for name in changed}
        apply(source)
        component = (source / "src/lib/components/chat/NedcomputeComputeSlider.svelte").read_text()
        composer = (source / "src/lib/components/chat/ChatWindow.svelte").read_text()
        # The disclosure is closed by default, both ranges live inside it, and
        # the composer mounts only one chip before the form closes.
        self.assertIn("<details bind:this={panel}", component)
        self.assertNotIn("<details open", component)
        self.assertEqual(component.count('type="range"'), 2)
        self.assertIn("</details>", component)
        # The panel stays open while it is used: it is not closed when focus moves (some
        # browsers move focus to the form when a slider is pressed), and its open state
        # outlives a re-render of the composer.
        self.assertNotIn("focusin", component)
        self.assertIn('<script lang="ts" module>', component)
        self.assertIn("open={open}", component)
        # A model named after a priority locks the speed slider; only the automatic one sets it.
        self.assertIn("disabled={model !== automatic}", component)
        self.assertEqual(composer.count("<NedcomputeComputeSlider model={currentModel.id} />"), 1)
        # The model and the caveat under the message field may take two lines, not overlap.
        self.assertIn("mt-1.5 flex min-h-5 flex-wrap", composer)
        # The side menu has no Models entry and no settings link; the control links to the
        # chats it used to name.
        menu = (source / "src/lib/components/NavMenu.svelte").read_text()
        self.assertNotIn('href="{base}/models"', menu)
        self.assertNotIn('href="{base}/settings/application"', menu)
        self.assertIn('href="{base}/models/{automatic}"', component)
        self.assertIn('href="{base}/models/nedcompute-auto"', component)
        self.assertEqual(before, {name: (source / name).read_bytes() for name in changed})
        # Test fail-closed behavior on a synthetic checkout, without touching
        # the real build tree or requiring network access.
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            subprocess.run(["git", "clone", "--shared", "--no-checkout", str(source), str(dest)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["git", "checkout", "--detach", PIN], cwd=dest, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            modified = dest / "src/hooks.server.ts"
            modified.write_text(modified.read_text() + "\n// unrelated local work\n")
            with self.assertRaises(RuntimeError):
                apply(dest)
            self.assertIn("unrelated local work", modified.read_text())

if __name__ == "__main__":
    unittest.main()

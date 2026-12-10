#!/usr/bin/env python3
"""Apply a small, idempotent demo profile to the pinned upstream tree.

Only accepts pristine pinned files or our exact patched versions. Never resets
or overwrites an unrelated modification.
"""
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE / "upstream.json").read_text())["commit"]

def replace(text, old, new, count=1):
    if text.count(old) != count:
        raise RuntimeError("Pinned upstream source no longer matches an expected patch anchor")
    return text.replace(old, new)

def patched_files(source):
    def original(path):
        return subprocess.check_output(["git", "show", f"{PIN}:{path}"], cwd=source, text=True)
    result = {}
    path = "src/lib/server/endpoints/openai/endpointOai.ts"
    old = original(path)
    new = replace(old, 'import { z } from "zod";',
                  'import { z } from "zod";\nimport { nedcomputeBody } from "$lib/server/nedcompute";')
    new = replace(new, 'const openai = new OpenAI({', 'const openai = new OpenAI({\n\t\tmaxRetries: 0,')
    begin = new.index("\t\t\tconst body = {")
    end = new.index("\n\t\t\t};", begin) + len("\n\t\t\t};")
    new = new[:begin] + """\t\t\tconst body = nedcomputeBody({
                model: modelId,
                messages: messagesOpenAI,
                stream: streamingSupported,
                subject: locals?.user?._id?.toString() ?? locals?.sessionId,
                conversation: conversationId?.toString(),
                budget: Reflect.get(locals ?? {}, "nedcomputeBudget"),
                speed: Reflect.get(locals ?? {}, "nedcomputeSpeed"),
            });""" + new[end:]
    new = replace(new, "body: { ...body, ...extraBody },", "body,", count=3)
    result[path] = (old, new)

    path = "src/lib/server/models.ts"
    old = original(path)
    new = replace(old, 'preprompt: m.prepromptUrl ? await fetch(m.prepromptUrl).then((r) => r.text()) : m.preprompt,',
                  'preprompt: "", // The audited demo adds no hidden system prompt.')
    new = replace(new, 'parameters: { ...m.parameters, stop_sequences: m.parameters?.stop },',
                  'parameters: { max_tokens: 256 },')
    new = replace(new, 'unlisted: m.unlisted ?? false,', """unlisted: m.unlisted ?? false,
    supportsTools: false,
    supportsReasoning: false,
    preservesReasoning: false,
    supportsArtifacts: false,
    systemRoleSupported: false,
    multimodal: false,
    multimodalAcceptedMimetypes: [],
    providers: [],
    defaultProvider: undefined,""")
    result[path] = (old, new)

    path = "src/lib/server/database.ts"
    old = original(path)
    new = replace(old, 'conversations\n\t\t\t.createIndex({ createdAt: 1 })',
                  'conversations\n\t\t\t.createIndex({ createdAt: 1 }, { expireAfterSeconds: 30 * 24 * 60 * 60 })')
    result[path] = (old, new)

    path = "src/hooks.server.ts"
    old = original(path)
    new = replace(old, 'import { building } from "$app/environment";',
                  'import { building } from "$app/environment";\nimport { base } from "$app/paths";\nimport { nedcomputeBlockedPath } from "$lib/server/nedcompute";')
    new = replace(new, '\treturn handleRequest(input);', """    if (nedcomputeBlockedPath(input.event.url.pathname.slice(base.length))) {
        return new Response("This feature is disabled for the NEDcompute text chat demo.", { status: 404 });
    }
\treturn handleRequest(input);""")
    result[path] = (old, new)

    path = "src/lib/components/chat/ChatWindow.svelte"
    old = original(path)
    start = old.index("\t// Respect per")
    end = old.index("\t// Get provider override", start)
    new = old[:start] + """\t// NEDcompute's demo contract is text-only and does not execute tools.
\tlet modelIsMultimodal = false;
\tlet modelSupportsTools = false;

""" + old[end:]
    start = new.index("\tlet activeMimeTypes = $derived(")
    end = new.index("\n\tlet isFileUploadEnabled", start)
    new = new[:start] + "\tlet activeMimeTypes: string[] = [];" + new[end:]
    new = replace(new, "if (!$settings.directPaste && textContent && textContent.length >= 3984) {",
                  "if (false && !$settings.directPaste && textContent && textContent.length >= 3984) {")
    index = new.index('href="{base}/settings/{currentModel.id}"')
    start = new.rfind("<a", 0, index)
    content_start = new.index(">\n", new.index('class="inline-flex min-w-0 items-center gap-1 hover:underline"', index)) + 2
    end = new.index("</a>", content_start)
    inner = new[content_start:end].replace('<CarbonCaretDown class="-ml-0.5 shrink-0 text-xxs" />', "")
    new = new[:start] + '<span class="inline-flex min-w-0 items-center gap-1">\n' + inner + "</span>" + new[end + 4:]
    new = replace(new, 'import { page } from "$app/state";',
                  'import { page } from "$app/state";\nimport NedcomputeComputeSlider from "./NedcomputeComputeSlider.svelte";')
    anchor = "\t\t\t\t\t\t{#if ML_ASSISTANT_MODE}\n\t\t\t\t\t\t\t<MlAssistantStrip"
    new = replace(new, anchor, "\t\t\t\t\t\t<NedcomputeComputeSlider model={currentModel.id} />\n" + anchor)
    result[path] = (old, new)

    path = "src/lib/components/chat/NedcomputeComputeSlider.svelte"
    result[path] = (None, """<script lang="ts">
    import { onMount } from "svelte";
    let { model }: { model: string } = $props();
    const budgets = [64, 128, 256];
    const computeLabels = ["Laag", "Gemiddeld", "Hoog"];
    const speeds = ["batch", "laag", "normaal", "spoed"];
    const speedLabels = ["Batch", "Economy", "Normaal", "Spoed"];
    const priceFactors = ["0,25×", "0,60×", "1×", "1,50×"];
    const defaults = new Map([
        ["nedcompute-veiling-automatisch", 2],
        ["nedcompute-veiling-batch", 0],
        ["nedcompute-veiling-laag", 1],
        ["nedcompute-veiling-normaal", 2],
        ["nedcompute-veiling-spoed", 3],
    ]);
    let computeIndex = $state(1);
    let speedPreference = $state<number | null>(null);
    let speedAvailable = $derived(defaults.has(model));
    let speedIndex = $derived(speedPreference ?? defaults.get(model) ?? 2);
    function cookie(name: string) {
        const entries = document.cookie.split(";").map(part => part.trim()).filter(part => part.startsWith(name + "="));
        return entries.length === 1 ? entries[0].slice(name.length + 1) : "";
    }
    function syncPreferences() {
        const budget = cookie("nedcompute_budget");
        computeIndex = budget === "64" ? 0 : budget === "256" ? 2 : 1;
        const speed = speeds.indexOf(cookie("nedcompute_speed"));
        speedPreference = speed < 0 ? null : speed;
    }
    onMount(() => {
        syncPreferences();
        window.addEventListener("focus", syncPreferences);
        return () => window.removeEventListener("focus", syncPreferences);
    });
    function setPreference(name: string, value: string) {
        document.cookie = name + "=" + value + "; Path=/chat; SameSite=Lax" +
            (location.protocol === "https:" ? "; Secure" : "");
    }
    function changeCompute(event: Event) {
        const value = (event.currentTarget as HTMLInputElement).valueAsNumber;
        if (!Number.isInteger(value) || value < 0 || value > 2) return;
        computeIndex = value;
        setPreference("nedcompute_budget", String(budgets[value]));
    }
    function changeSpeed(event: Event) {
        const value = (event.currentTarget as HTMLInputElement).valueAsNumber;
        if (!speedAvailable || !Number.isInteger(value) || value < 0 || value > 3) return;
        speedPreference = value;
        setPreference("nedcompute_speed", speeds[value]);
    }
</script>

<div class="mx-3 mt-2 grid grid-cols-1 gap-3 rounded-lg border border-gray-200 px-3 py-2 text-xs sm:grid-cols-2 dark:border-gray-700">
    <label class="flex flex-col gap-1">
        <span class="flex items-center justify-between gap-2">
            <span class="font-medium">Snelheid</span>
            <span aria-live="polite">{speedAvailable ? speedLabels[speedIndex] + " · " + priceFactors[speedIndex] : "Niet beschikbaar"}</span>
        </span>
        <input type="range" min="0" max="3" step="1" value={speedIndex} disabled={!speedAvailable}
            aria-label="Snelheid" aria-valuetext={speedLabels[speedIndex] + ", prijsfactor " + priceFactors[speedIndex]}
            oninput={changeSpeed} class="w-full cursor-pointer accent-blue-600 disabled:opacity-40" />
        <span class="flex justify-between opacity-70"><span>Economisch</span><span>Snel</span></span>
        <span class="opacity-70">{speedAvailable ? "Veilingprioriteit; geen gegarandeerde wachttijd." : "Alleen beschikbaar voor veilingmodellen."}</span>
    </label>
    <label class="flex flex-col gap-1">
        <span class="flex items-center justify-between gap-2">
            <span class="font-medium">Compute</span>
            <span aria-live="polite">{computeLabels[computeIndex]} · max. {budgets[computeIndex]} tokens</span>
        </span>
        <input type="range" min="0" max="2" step="1" value={computeIndex}
            aria-label="Compute" aria-valuetext={computeLabels[computeIndex] + ", maximaal " + budgets[computeIndex] + " tokens"}
            oninput={changeCompute} class="w-full cursor-pointer accent-blue-600" />
        <span class="flex justify-between opacity-70"><span>Minder</span><span>Meer</span></span>
        <span class="opacity-70">Uitvoerbudget; geen instelling voor interne redeneerkracht.</span>
    </label>
</div>
""")

    path = "src/lib/components/NavMenu.svelte"
    old = original(path)
    new = replace(old, "{#if user?.username || user?.email}\n\t\t<button\n\t\t\tonclick={() => (showMcpModal = true)}", "{#if false}\n\t\t<button\n\t\t\tonclick={() => (showMcpModal = true)}")
    index = new.index('href="{base}/settings/application"')
    start = new.rfind("<a", 0, index)
    end = new.index("</a>", index) + 4
    new = new[:start] + new[end:]
    result[path] = (old, new)

    path = "src/routes/models/+page.svelte"
    old = original(path)
    index = old.index('title="Model settings"')
    start = old.rfind("<button", 0, index)
    end = old.index("</button>", index) + len("</button>")
    result[path] = (old, old[:start] + old[end:])

    path = "src/lib/server/textGeneration/mcp/runMcpFlow.ts"
    old = original(path)
    anchor = "}): AsyncGenerator<MessageUpdate, McpFlowResult, undefined> {"
    new = replace(old, anchor, anchor + '\n\t// The public demo never enters an external tool execution path.\n\treturn "not_applicable";')
    result[path] = (old, new)

    path = "src/lib/server/generation/conversationRequest.ts"
    old = original(path)
    new = replace(old, "const form = await request.formData();", """const form = await request.formData();
    if (form.getAll("files").length > 0) {
        error(400, "File uploads are disabled for the text-only NEDcompute demo.");
    }""")
    new = 'import { nedcomputeBudgetFromCookie, nedcomputeSpeedFromCookie } from "$lib/server/nedcompute";\n' + new
    new = replace(new, "const form = await request.formData();",
                  'Object.assign(locals, { nedcomputeBudget: nedcomputeBudgetFromCookie(request.headers.get("cookie")), nedcomputeSpeed: nedcomputeSpeedFromCookie(request.headers.get("cookie")) });\n    const form = await request.formData();')
    result[path] = (old, new)

    path = "src/lib/server/nedcompute.ts"
    result[path] = (None, (HERE / "adapter.ts").read_text())
    return result

def apply(source):
    source = Path(source).resolve()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    if head != PIN:
        raise RuntimeError("Refusing to patch an unpinned Hugging Face checkout")
    files = patched_files(source)
    for path, (old, new) in files.items():
        dest = source / path
        current = dest.read_text() if dest.exists() else None
        if current not in (old, new):
            raise RuntimeError(f"Unrecognized local edit; preserved without changes: {path}")
    for path, (_, new) in files.items():
        dest = source / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists() or dest.read_text() != new:
            dest.write_text(new)
    return list(files)

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    print("Verified/applied NEDcompute demo patches:", len(apply(args.source)))

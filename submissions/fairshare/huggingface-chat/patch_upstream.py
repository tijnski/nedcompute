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
                classification: Reflect.get(locals ?? {}, "nedcomputeClassification"),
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
    # Keep the composer uncluttered: a compact settings chip at the bottom, above
    # the existing model/caveat line and to the left of the absolute send button.
    anchor = "\t\t\t\t\t</form>"
    new = replace(new, anchor, """\t\t\t\t\t\t{#if !isReadOnly && !isRecording && !isTranscribing && !lastIsError}
                            <div class="flex min-h-10 items-center py-0.5 pl-2.5 pr-24">
                                <NedcomputeComputeSlider model={currentModel.id} />
                            </div>
                        {/if}
""" + anchor)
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
    let panel: HTMLDetailsElement | undefined = $state();
    let trigger: HTMLElement | undefined = $state();
    const classifications = [
        { id: "openbaar", label: "Openbaar", rule: "Eigen, federatie, onderzoek of aanbieder onder voorwaarden." },
        { id: "intern", label: "Intern", rule: "Eigen, federatie, onderzoek of aanbieder onder strengere voorwaarden." },
        { id: "vertrouwelijk", label: "Vertrouwelijk", rule: "Alleen eigen organisatie of overheidsfederatie." },
        { id: "bijzonder", label: "Bijzonder", rule: "Alleen eigen organisatie." },
    ];
    let classificationPreference = $state<string | null>(null);
    let classification = $derived(classificationPreference ?? (defaults.has(model) ? "openbaar" : "intern"));
    let classRule = $derived(classifications.find(item => item.id === classification)?.rule ?? "");
    let sealed = $derived(classification === "vertrouwelijk" || classification === "bijzonder");
    let wrongModel = $derived(!sealed && classification !== (defaults.has(model) ? "openbaar" : "intern"));
    let computeIndex = $state(1);
    let speedPreference = $state<number | null>(null);
    let speedAvailable = $derived(defaults.has(model));
    let speedIndex = $derived(speedPreference ?? defaults.get(model) ?? 2);
    function cookie(name: string) {
        const entries = document.cookie.split(";").map(part => part.trim()).filter(part => part.startsWith(name + "="));
        return entries.length === 1 ? entries[0].slice(name.length + 1) : "";
    }
    function syncPreferences() {
        const chosen = cookie("nedcompute_classification");
        classificationPreference = classifications.some(item => item.id === chosen) ? chosen : null;
        const budget = cookie("nedcompute_budget");
        computeIndex = budget === "64" ? 0 : budget === "256" ? 2 : 1;
        const speed = speeds.indexOf(cookie("nedcompute_speed"));
        speedPreference = speed < 0 ? null : speed;
    }
    onMount(() => {
        syncPreferences();
        function closePanel() {
            if (panel) panel.open = false;
        }
        function outside(event: Event) {
            if (panel?.open && event.target instanceof Node && !panel.contains(event.target)) {
                closePanel();
            }
        }
        function escape(event: KeyboardEvent) {
            if (panel?.open && event.key === "Escape") {
                event.preventDefault();
                closePanel();
                trigger?.focus();
            }
        }
        const form = panel?.closest("form");
        window.addEventListener("focus", syncPreferences);
        document.addEventListener("pointerdown", outside);
        document.addEventListener("focusin", outside);
        document.addEventListener("keydown", escape);
        form?.addEventListener("submit", closePanel);
        return () => {
            window.removeEventListener("focus", syncPreferences);
            document.removeEventListener("pointerdown", outside);
            document.removeEventListener("focusin", outside);
            document.removeEventListener("keydown", escape);
            form?.removeEventListener("submit", closePanel);
        };
    });
    function setPreference(name: string, value: string) {
        document.cookie = name + "=" + value + "; Path=/chat; SameSite=Lax" +
            (location.protocol === "https:" ? "; Secure" : "");
    }
    function changeClassification(event: Event) {
        const value = (event.currentTarget as HTMLSelectElement).value;
        if (!classifications.some(item => item.id === value)) return;
        classificationPreference = value;
        setPreference("nedcompute_classification", value);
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

<div class="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
<details bind:this={panel} class="group relative min-w-0 max-w-full">
    <summary bind:this={trigger}
        class="flex h-8 w-fit max-w-full cursor-pointer list-none items-center gap-1 rounded-full border border-gray-300 bg-white px-2 text-xs font-medium text-gray-700 select-none hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-100 dark:hover:bg-gray-600 [&::-webkit-details-marker]:hidden"
        title="Snelheid en compute instellen">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" class="size-4 shrink-0" aria-hidden="true">
            <path d="M4 7h4m4 0h8M4 17h8m4 0h4"/>
            <circle cx="10" cy="7" r="2"/><circle cx="14" cy="17" r="2"/>
        </svg>
        <span class="truncate">Compute</span>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="size-3 shrink-0 transition-transform group-open:rotate-180" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
    </summary>
    <div class="absolute bottom-full left-0 z-50 mb-2 grid max-h-[50dvh] w-[min(15rem,calc(100vw-3.5rem))] gap-2 overflow-y-auto rounded-lg border border-gray-200 bg-white p-2.5 text-xs text-gray-700 shadow-lg dark:border-gray-600 dark:bg-gray-800 dark:text-gray-100">
    <label class="flex flex-col gap-0.5">
        <span class="flex items-center justify-between gap-2">
            <span class="font-medium">Snelheid</span>
            <span aria-live="polite">{speedAvailable ? speedLabels[speedIndex] + " · " + priceFactors[speedIndex] : "Niet beschikbaar"}</span>
        </span>
        <input type="range" min="0" max="3" step="1" value={speedIndex} disabled={!speedAvailable}
            title={speedAvailable ? "Veilingprioriteit; geen gegarandeerde wachttijd." : "Alleen beschikbaar voor veilingmodellen."} aria-label="Snelheid (veilingprioriteit)" aria-valuetext={speedLabels[speedIndex] + ", prijsfactor " + priceFactors[speedIndex]}
            oninput={changeSpeed} class="h-5 w-full cursor-pointer accent-blue-600 disabled:opacity-40" />
    </label>
    <label class="flex flex-col gap-0.5">
        <span class="flex items-center justify-between gap-2">
            <span class="font-medium">Compute</span>
            <span aria-live="polite">{budgets[computeIndex]} tokens</span>
        </span>
        <input type="range" min="0" max="2" step="1" value={computeIndex}
            title="Uitvoerbudget; geen interne redeneerkracht." aria-label="Compute (uitvoerbudget)" aria-valuetext={computeLabels[computeIndex] + ", maximaal " + budgets[computeIndex] + " tokens"}
            oninput={changeCompute} class="h-5 w-full cursor-pointer accent-blue-600" />
    </label>
    </div>
</details>
    <label class="inline-flex h-8 max-w-full items-center gap-1 rounded-full border border-gray-300 bg-white px-2 text-xs dark:border-gray-600 dark:bg-gray-700" title={classRule}>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" class="size-3.5 shrink-0" aria-hidden="true"><rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/></svg>
        <select aria-label="Dataclassificatie" value={classification} onchange={changeClassification}
            class="max-w-[8rem] cursor-pointer bg-transparent text-xs font-medium focus-visible:outline-blue-600">
            {#each classifications as item}
                <option value={item.id}>{item.label}</option>
            {/each}
        </select>
    </label>
    {#if sealed}
        <p role="status" class="w-full text-xs text-gray-600 dark:text-gray-300">{classRule} Vrije tekst geblokkeerd; <a class="underline" href="/demo">test met synthetische opdracht</a>.</p>
    {:else if wrongModel}
        <p role="status" class="w-full text-xs text-gray-600 dark:text-gray-300">{classification === "intern" ? "Kies nedcompute-auto in een nieuwe chat." : "Kies een veilingmodel in een nieuwe chat."}</p>
    {/if}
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

    path = "src/lib/types/Conversation.ts"
    old = original(path)
    new = replace(old, "\tmodel: string;", "\tmodel: string;\n\tnedcomputeClassification?: \"openbaar\" | \"intern\";")
    result[path] = (old, new)

    path = "src/lib/server/generation/conversationRequest.ts"
    old = original(path)
    new = replace(old, "const form = await request.formData();", """const form = await request.formData();
    if (form.getAll("files").length > 0) {
        error(400, "File uploads are disabled for the text-only NEDcompute demo.");
    }""")
    new = 'import { nedcomputeBudgetFromCookie, nedcomputeSpeedFromCookie, nedcomputeClassificationFromCookie, nedcomputeClassificationForModel } from "$lib/server/nedcompute";\n' + new
    new = replace(new, "const form = await request.formData();", """const cookieHeader = request.headers.get("cookie");
    const classification = (() => {
        try {
            return nedcomputeClassificationForModel(model.id, nedcomputeClassificationFromCookie(cookieHeader));
        } catch (reason) {
            error(403, reason instanceof Error ? reason.message : "Dataclassificatie geweigerd.");
        }
    })();
    // Pin the class before reading or storing a new prompt. Do not replay an internal
    // conversation through the public auction after a cookie or model change.
    if (classification !== "openbaar" && classification !== "intern") {
        error(403, "Dataclassificatie geweigerd.");
    }
    const classClaim = await collections.conversations.updateOne(
        { _id: convId, ...authCondition(locals), model: conv.model,
          $and: [{ $or: [{ nedcomputeClassification: { $exists: false } }, { nedcomputeClassification: classification }] }] },
        { $set: { nedcomputeClassification: classification } }
    );
    if (!classClaim.matchedCount) {
        error(403, "Dataclassificatie is vastgezet voor deze chat. Start een nieuwe chat.");
    }
    Object.assign(locals, { nedcomputeBudget: nedcomputeBudgetFromCookie(cookieHeader), nedcomputeSpeed: nedcomputeSpeedFromCookie(cookieHeader), nedcomputeClassification: classification });
    const form = await request.formData();""")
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

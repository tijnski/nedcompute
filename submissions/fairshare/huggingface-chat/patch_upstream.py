#!/usr/bin/env python3
"""Apply a small, idempotent demo profile to the pinned upstream tree.

Only accepts pristine pinned files or our exact patched versions. Never resets
or overwrites an unrelated modification.
"""
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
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
    # The line under the message field holds the model and, before the first message, the
    # caveat. Upstream keeps them on one line of fixed height; this caveat is longer than
    # that line is wide and ran over the model. It may take a second line instead.
    new = replace(new, '"mt-1.5 flex h-5 items-center self-stretch px-0.5 text-xs whitespace-nowrap text-gray-400/90 max-md:mb-2 max-sm:gap-2": true,',
                  '"mt-1.5 flex min-h-5 flex-wrap items-center gap-x-3 gap-y-0.5 self-stretch px-0.5 text-xs text-gray-400/90 max-md:mb-2 max-sm:gap-2": true,')
    result[path] = (old, new)

    # The NEDcompute mark in place of the upstream chat logo and site icons. The upstream
    # PNG icons stay as they are: they are used only when the chat is installed as an app.
    mark, mark_white = ((ASSETS / name).read_text() for name in ("nedcompute-mark.svg", "nedcompute-mark-white.svg"))
    for path in ("static/chatui/logo.svg", "static/chatui/icon.svg", "static/chatui/favicon.svg", "static/chatui/favicon-dev.svg"):
        result[path] = (original(path), mark)
    # A file under an upstream name stays in the edge cache for hours after a new build, so
    # the pages refer to the mark under names of its own.
    result["static/chatui/nedcompute-mark.svg"] = (None, mark)
    result["static/chatui/nedcompute-mark-white.svg"] = (None, mark_white)
    path = "src/routes/+layout.svelte"
    old = original(path)
    new = replace(old, 'href="{publicConfig.assetPath}/icon.svg"', 'href="{publicConfig.assetPath}/nedcompute-mark.svg"')
    new = replace(new, 'href="{publicConfig.assetPath}/favicon.svg"', 'href="{publicConfig.assetPath}/nedcompute-mark.svg"')
    new = replace(new, 'href="{publicConfig.assetPath}/favicon-dark.svg"', 'href="{publicConfig.assetPath}/nedcompute-mark-white.svg"')
    result[path] = (old, new)
    path = "src/lib/components/icons/Logo.svelte"
    old = original(path)
    new = replace(old, """<img
	width="32"
	height="32"
	class={classNames}
	alt="{publicConfig.PUBLIC_APP_NAME} logo"
	src="{publicConfig.assetPath}/logo.svg"
/>""", """<!-- The NEDcompute mark: its own colours on a light page, the white variant on a dark one. -->
<img
	width="32"
	height="32"
	class="{classNames.replaceAll('dark:invert', '')} dark:hidden"
	alt="{publicConfig.PUBLIC_APP_NAME} logo"
	src="{publicConfig.assetPath}/nedcompute-mark.svg"
/>
<img
	width="32"
	height="32"
	class="{classNames.replaceAll('dark:invert', '')} hidden dark:block"
	alt=""
	src="{publicConfig.assetPath}/nedcompute-mark-white.svg"
/>""")
    result[path] = (old, new)

    path = "src/lib/components/chat/NedcomputeComputeSlider.svelte"
    result[path] = (None, """<script lang="ts" module>
    // Kept outside the component, so that a re-render of the composer around this control
    // does not close the panel while someone is using it.
    let open = $state(false);
</script>

<script lang="ts">
    import { onMount } from "svelte";
    import { base } from "$app/paths";
    let { model }: { model: string } = $props();
    // The length of the answer: the most tokens it may count, and what the engine is asked for.
    const budgets = [64, 128, 256];
    const lengths = [
        { label: "Kort", detail: "Een of twee zinnen, hooguit 64 tokens." },
        { label: "Gemiddeld", detail: "Hooguit vier zinnen, hooguit 128 tokens." },
        { label: "Lang", detail: "Enkele alinea's, hooguit 256 tokens. Duurt tot ongeveer 15 seconden en kost meer credits." },
    ];
    // The stops of the speed slider. "auto" lets the auction choose the cheapest class that
    // fits; it is offered by the automatic model only.
    const speeds = [
        { id: "auto", label: "Auto", detail: "De veiling kiest de goedkoopste klasse die past." },
        { id: "batch", label: "Batch", detail: "Prijsfactor 0,25×. Doeltijd 8 uur." },
        { id: "laag", label: "Laag", detail: "Prijsfactor 0,6×. Doeltijd 15 minuten." },
        { id: "normaal", label: "Normaal", detail: "Prijsfactor 1×. Doeltijd 1 minuut." },
        { id: "spoed", label: "Spoed", detail: "Prijsfactor 1,5×. Doeltijd 5 seconden: altijd één korte zin." },
    ];
    const automatic = "nedcompute-veiling-automatisch";
    // A model that is named after a priority keeps that priority: the slider shows it, locked.
    const fixed = new Map([
        ["nedcompute-veiling-batch", 1],
        ["nedcompute-veiling-laag", 2],
        ["nedcompute-veiling-normaal", 3],
        ["nedcompute-veiling-spoed", 4],
    ]);
    let panel: HTMLDetailsElement | undefined = $state();
    let trigger: HTMLElement | undefined = $state();
    const classifications = [
        { id: "openbaar", label: "Openbaar", rule: "Eigen, federatie, onderzoek of aanbieder onder voorwaarden." },
        { id: "intern", label: "Intern", rule: "Eigen, federatie, onderzoek of aanbieder onder strengere voorwaarden." },
        { id: "vertrouwelijk", label: "Vertrouwelijk", rule: "Alleen eigen organisatie of overheidsfederatie." },
        { id: "bijzonder", label: "Bijzonder", rule: "Alleen eigen organisatie." },
    ];
    let auction = $derived(model === automatic || fixed.has(model));
    let classificationPreference = $state<string | null>(null);
    let classification = $derived(classificationPreference ?? (auction ? "openbaar" : "intern"));
    let classRule = $derived(classifications.find(item => item.id === classification)?.rule ?? "");
    let sealed = $derived(classification === "vertrouwelijk" || classification === "bijzonder");
    let wrongModel = $derived(!sealed && classification !== (auction ? "openbaar" : "intern"));
    let computeIndex = $state(1);
    let speedPreference = $state(0);
    let speedLocked = $derived(fixed.has(model));
    let speedIndex = $derived(fixed.get(model) ?? (model === automatic ? speedPreference : 0));
    let speedNote = $derived(
        !auction ? "Alleen voor de veilingmodellen." :
        speedLocked ? "Vast door het model van deze chat." :
        speeds[speedIndex].detail
    );
    // Spoed has a deadline of seconds: its answer is one short sentence, whatever the length says.
    let urgent = $derived(auction && speeds[speedIndex].id === "spoed");
    let lengthNote = $derived(urgent ? "Spoed geeft altijd één korte zin. De lengte geldt voor de andere snelheden." : lengths[computeIndex].detail);
    let chip = $derived((auction ? speeds[speedIndex].label + " · " : "") + (urgent ? "één zin" : lengths[computeIndex].label));
    function cookie(name: string) {
        const entries = document.cookie.split(";").map(part => part.trim()).filter(part => part.startsWith(name + "="));
        return entries.length === 1 ? entries[0].slice(name.length + 1) : "";
    }
    function syncPreferences() {
        const chosen = cookie("nedcompute_classification");
        classificationPreference = classifications.some(item => item.id === chosen) ? chosen : null;
        const budget = cookie("nedcompute_budget");
        computeIndex = budget === "64" ? 0 : budget === "256" ? 2 : 1;
        const speed = speeds.findIndex(item => item.id === cookie("nedcompute_speed"));
        speedPreference = speed < 0 ? 0 : speed;
    }
    onMount(() => {
        syncPreferences();
        // The panel closes on a press outside it, on Escape and when the message is sent.
        // It does not close when focus moves: some browsers move focus to the form when a
        // slider is pressed, and that must not close what is being used.
        function outside(event: Event) {
            if (open && panel && event.target instanceof Node && !panel.contains(event.target)) open = false;
        }
        function escape(event: KeyboardEvent) {
            if (open && event.key === "Escape") {
                event.preventDefault();
                open = false;
                trigger?.focus();
            }
        }
        function sent() {
            open = false;
        }
        const form = panel?.closest("form");
        window.addEventListener("focus", syncPreferences);
        document.addEventListener("pointerdown", outside);
        document.addEventListener("keydown", escape);
        form?.addEventListener("submit", sent);
        return () => {
            window.removeEventListener("focus", syncPreferences);
            document.removeEventListener("pointerdown", outside);
            document.removeEventListener("keydown", escape);
            form?.removeEventListener("submit", sent);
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
    function setCompute(value: number) {
        if (!Number.isInteger(value) || value < 0 || value > 2) return;
        computeIndex = value;
        setPreference("nedcompute_budget", String(budgets[value]));
    }
    function setSpeed(value: number) {
        if (model !== automatic || !Number.isInteger(value) || value < 0 || value > 4) return;
        speedPreference = value;
        setPreference("nedcompute_speed", speeds[value].id);
    }
    // A press inside the panel is the panel's own: the composer around it does not act on it.
    function keep(event: Event) {
        event.stopPropagation();
    }
</script>

<div class="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
<details bind:this={panel} open={open} ontoggle={(event) => (open = event.currentTarget.open)} class="group relative min-w-0 max-w-full">
    <summary bind:this={trigger}
        class="flex h-8 w-fit max-w-full cursor-pointer list-none items-center gap-1.5 rounded-full border border-gray-300 bg-white px-2.5 text-xs font-medium text-gray-700 select-none hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-200 dark:hover:bg-gray-600 [&::-webkit-details-marker]:hidden"
        title="Snelheid en lengte van het antwoord instellen">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" class="size-4 shrink-0" aria-hidden="true">
            <path d="M4 7h4m4 0h8M4 17h8m4 0h4"/>
            <circle cx="10" cy="7" r="2"/><circle cx="14" cy="17" r="2"/>
        </svg>
        <span class="truncate">{chip}</span>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="size-3 shrink-0 transition-transform group-open:rotate-180" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
    </summary>
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div onpointerdown={keep} onmousedown={keep} onclick={keep} ontouchstart={keep} onkeydown={(event) => { if (event.key !== "Escape") keep(event); }}
        class="absolute bottom-full left-0 z-50 mb-2 grid w-[min(20rem,calc(100vw-2.5rem))] gap-4 rounded-2xl border border-gray-200 bg-white p-4 text-xs text-gray-700 shadow-xl dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200">
    <div class="grid gap-1.5">
        <div class="flex items-baseline justify-between gap-2">
            <span class="text-sm font-semibold">Snelheid</span>
            <span aria-live="polite" class="font-medium">{auction ? speeds[speedIndex].label : "Niet beschikbaar"}</span>
        </div>
        <input type="range" min="0" max="4" step="1" value={speedIndex} disabled={model !== automatic}
            aria-label="Snelheid (veilingprioriteit)" aria-valuetext={speeds[speedIndex].label + ". " + speedNote}
            oninput={(event) => setSpeed(event.currentTarget.valueAsNumber)} class="h-6 w-full cursor-pointer accent-blue-600 disabled:cursor-not-allowed disabled:opacity-40" />
        <div class="flex justify-between gap-1" aria-hidden="true">
            {#each speeds as stop, index}
                <button type="button" tabindex="-1" disabled={model !== automatic} onclick={() => setSpeed(index)}
                    class={"rounded px-1 py-0.5 disabled:cursor-not-allowed " + (index === speedIndex && auction ? "font-semibold text-blue-700 dark:text-blue-300" : "text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-100")}>{stop.label}</button>
            {/each}
        </div>
        <p class="text-gray-600 dark:text-gray-300">{speedNote}
            {#if speedLocked}<a class="underline" href="{base}/models/{automatic}">Open een chat waarin je de snelheid zelf instelt.</a>{/if}</p>
    </div>
    <div class="grid gap-1.5">
        <div class="flex items-baseline justify-between gap-2">
            <span class="text-sm font-semibold">Lengte van het antwoord</span>
            <span aria-live="polite" class="font-medium">{urgent ? "Eén zin" : lengths[computeIndex].label}</span>
        </div>
        <input type="range" min="0" max="2" step="1" value={computeIndex} disabled={urgent}
            aria-label="Lengte van het antwoord (uitvoerbudget)" aria-valuetext={lengths[computeIndex].label + ". " + lengthNote}
            oninput={(event) => setCompute(event.currentTarget.valueAsNumber)} class="h-6 w-full cursor-pointer accent-blue-600 disabled:cursor-not-allowed disabled:opacity-40" />
        <div class="flex justify-between gap-1" aria-hidden="true">
            {#each lengths as stop, index}
                <button type="button" tabindex="-1" disabled={urgent} onclick={() => setCompute(index)}
                    class={"rounded px-1 py-0.5 disabled:cursor-not-allowed " + (index === computeIndex && !urgent ? "font-semibold text-blue-700 dark:text-blue-300" : "text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-100")}>{stop.label}</button>
            {/each}
        </div>
        <p class="text-gray-600 dark:text-gray-300">{lengthNote}</p>
    </div>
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
        <p role="status" class="w-full text-xs text-gray-600 dark:text-gray-300">
            {#if classification === "intern"}
                Intern loopt via het interne mockmodel, niet via de veiling. <a class="underline" href="{base}/models/nedcompute-auto">Open daar een chat.</a>
            {:else}
                Openbaar loopt via de veiling. <a class="underline" href="{base}/models/{automatic}">Open daar een chat.</a>
            {/if}
        </p>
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
    # No Models entry in the menu. The speed control under the message field covers every
    # auction priority on the default model; a model's own page stays reachable by its address.
    index = new.index('href="{base}/models"')
    start = new.rfind("<a", 0, index)
    end = new.index("</a>", index) + 4
    if "Models" not in new[start:end] or new.count('href="{base}/models"') != 1:
        raise RuntimeError("Pinned upstream source no longer matches an expected patch anchor")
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

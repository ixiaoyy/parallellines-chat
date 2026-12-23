"""已验证账号的新对话首页先开放原生输入框；原模型与工具准备完成后才开放发送。"""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent


def once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("home_startup_source_anchor_changed:" + before.splitlines()[0])
    return source.replace(before, after, 1)


def patch_layout(source):
    source = once(source, "tick, getContext } from 'svelte';",
                  "tick, getContext, setContext } from 'svelte';\n\timport { writable } from 'svelte/store';\n\timport { DRAFT_KEY } from '$lib/apis/main-unified-browser.mjs';")
    source = once(source, "\tlet startupError = false;",
                  """\tlet startupError = false;
\tconst homeStartup = writable<'pending' | 'ready' | 'failed'>('pending');
\tsetContext('pl:home-startup', homeStartup);
\tlet earlyHomeUrl = '';
\t// 离开本次首页后不提前挂载其它路由，返回也走正常初始化。
\t$: if (earlyHomeUrl && $page.url.href !== earlyHomeUrl) earlyHomeUrl = '';""")
    source = once(source, "\tconst setUserSettings = async ",
                  """\t/** 原编辑器也会保存一份空草稿；只把确有内容或无法识别的记录交给原恢复流程。 */
\tconst hasHomeDraft = () => {
\t\tconst raw = sessionStorage.getItem('chat-input');
\t\tif (raw === null) return false;
\t\ttry {
\t\t\tconst draft = JSON.parse(raw);
\t\t\treturn draft?.prompt !== '' || Object.entries(draft).some(([key, value]) =>
\t\t\t\tkey !== 'prompt' && (Array.isArray(value) ? value.length > 0 : value !== false));
\t\t} catch {
\t\t\t// 旧的异常格式不由性能优化清理或覆盖。
\t\t\treturn true;
\t\t}
\t};

\tconst setUserSettings = async """)
    source = once(source, "\t\tawait cb();", "\t\tawait cb(userSettings != null);")
    source = once(source, "cb?: () => Promise<void>", "cb?: (settingsLoaded: boolean) => Promise<void>")
    source = once(source, "\t\tbanners.set(bannersData);",
                  """\t\t// 原读取遇到网络错误可能返回 null，不能把公告状态写成不可渲染的数据。
\t\tif (!Array.isArray(bannersData)) throw new Error('Invalid banner response');
\t\tbanners.set(bannersData);""")
    source = once(source, "\t\tclearChatInputStorage();\n\t\ttry {",
                  """\t\tclearChatInputStorage();
\t\tconst entry = $page.url;
\t\tconst plainHome = $config?.features?.main_unified_login &&
\t\t\tentry.pathname === '/' && !entry.search && !entry.hash && !window.electronAPI &&
\t\t\twindow.top === window;
\t\tconst readBanners = (signal: AbortSignal) =>
\t\t\tsetBanners(signal).catch((e) => { if (!signal.aborted) console.error('Failed to load banners:', e); });
\t\t// 横幅只是公告；普通首页保留同一个请求和截止，但不再等它才能发送。
\t\tif (plainHome) {
\t\t\tvoid startupRequests.run(readBanners).catch((e) => {
\t\t\t\tif (!destroyed && !startupRequests.signal.aborted) console.error('Failed to load banners:', e);
\t\t\t});
\t\t}
\t\ttry {""")
    source = once(source,
                  "\t\t\t\tsetBanners(signal).catch((e) => { if (!signal.aborted) console.error('Failed to load banners:', e); }),",
                  "\t\t\t\tplainHome ? undefined : readBanners(signal),")
    source = once(source, "\t\t\t\tsetUserSettings(async () => {",
                  """\t\t\t\tsetUserSettings(async (settingsLoaded) => {
\t\t\t\t\t// 先应用字号、编辑器和临时对话设置。草稿/工具回跳仍走原来的完整启动。
\t\t\t\t\tif (plainHome && settingsLoaded && $page.url.href === entry.href &&
\t\t\t\t\t\t!$temporaryChatEnabled && !$settings?.temporaryChatByDefault && $settings?.landingPageMode !== 'chat' &&
\t\t\t\t\t\t!$user?.permissions?.chat?.temporary_enforced &&
\t\t\t\t\t\t!hasHomeDraft() &&
\t\t\t\t\t\t!sessionStorage.getItem(DRAFT_KEY) &&
\t\t\t\t\t\t!sessionStorage.getItem('pendingOAuthToolId')) {
\t\t\t\t\t\tearlyHomeUrl = entry.href;
\t\t\t\t\t}""")
    source = once(source, "\t\t\tstartupError = true;", "\t\t\tstartupError = true;\n\t\t\thomeStartup.set('failed');")
    source = once(source, "\n\t\tloaded = true;\n\t});",
                  "\n\t\tif (destroyed || startupRequests.signal.aborted) return;\n\t\thomeStartup.set('ready');\n\t\tloaded = true;\n\t});")
    return once(source, "{#if loaded}\n\t\t\t\t\t<main",
                "{#if loaded || (earlyHomeUrl && $page.url.href === earlyHomeUrl)}\n\t\t\t\t\t<main")


def patch_home(source):
    source = once(source, "import { onMount } from 'svelte';",
                  "import { onMount, getContext } from 'svelte';\n\timport type { Readable } from 'svelte/store';")
    source = once(source, "\n\tonMount(", "\n\tconst homeStartup = getContext<Readable<'pending' | 'ready' | 'failed'>>('pl:home-startup');\n\n\tonMount(")
    return once(source, "<Chat />", "<Chat {homeStartup} />")


def patch_chat(source):
    source = once(source, "import { get, writable, type Unsubscriber, type Writable }",
                  "import { get, readable, writable, type Readable, type Unsubscriber, type Writable }")
    source = once(source, "\tlet loading = true;",
                  """\t// 只有新对话首页传入启动状态。其他 Chat 调用方从挂载起沿用原流程。
\texport let homeStartup: Readable<'pending' | 'ready' | 'failed'> = readable('ready');
\tlet homePreparing = get(homeStartup) === 'pending';
\tlet homeDefaultsFailed = false;
\tlet gateFirstSend = homePreparing;
\tlet homeInputState: 'pending' | 'ready' | 'failed';
\t$: if (gateFirstSend && !homePreparing && modelDefaults &&
\t\tselectedModelIds.some((id) => $models.some((model) => model.id === id))) gateFirstSend = false;
\t$: homeInputState = homePreparing
\t\t? ($homeStartup === 'failed' || homeDefaultsFailed ? 'failed' : 'pending')
\t\t: 'ready';
\tlet loading = true;""")
    source = once(source, "\t\t\tchatIdProp === '' &&\n\t\t\t$models.length > 0", "\t\t\t!homePreparing && chatIdProp === '' &&\n\t\t\t$models.length > 0")
    source = once(source, "\t\t\t\tinitNewChat();\n\t\t\t}\n\n\t\t\tstopAudio();",
                  "\t\t\t\tif (!homePreparing) initNewChat();\n\t\t\t}\n\n\t\t\tstopAudio();")
    source = once(source, """\t\tinit();

\t\treturn () => {
\t\t\ttry {
\t\t\t\tcancelBrowserInteractions();""",
                  """\t\tconst editorInitialized = init();
\t\tlet mounted = true;
\t\tlet completingHome = false;
\t\tconst finishHomeStartup = async () => {
\t\t\ttry {
\t\t\t\tawait editorInitialized;
\t\t\t\tif (!mounted) return;
\t\t\t\t// 走原模型选择和工具默认值；不重挂编辑器、不恢复旧内容覆盖刚输入的草稿。
\t\t\t\tawait initNewChat(true);
\t\t\t\tif (!mounted) return;
\t\t\t\t// 模型目录为空时仍开放模型选择/原授权恢复；有模型却取不到默认值则显示重试。
\t\t\t\tif (selectedModelIds.some(Boolean) && !modelDefaults) {
\t\t\t\t\thomeDefaultsFailed = true;
\t\t\t\t\treturn;
\t\t\t\t}
\t\t\t\thomePreparing = false;
\t\t\t} catch (error) {
\t\t\t\tif (!mounted) return;
\t\t\t\thomeDefaultsFailed = true;
\t\t\t\tconsole.error('Chat defaults initialization failed:', error);
\t\t\t}
\t\t};
\t\tconst stopHomeStartup = homePreparing ? homeStartup.subscribe((state) => {
\t\t\tif (state !== 'ready' || completingHome) return;
\t\t\tcompletingHome = true;
\t\t\tvoid finishHomeStartup();
\t\t}) : null;

\t\treturn () => {
\t\t\tmounted = false;
\t\t\tstopHomeStartup?.();
\t\t\ttry {
\t\t\t\tcancelBrowserInteractions();""")
    source = once(source, "\tconst initNewChat = async () => {",
                  """\t/** 初始化新对话。启动期提前开放编辑时，保留当前输入，不从会话草稿回填。 */
\tconst initNewChat = async (preserveStartupPrompt = false) => {""")
    source = once(source, "\t\tawait restoreChatInput(sessionStorage.getItem('chat-input'));",
                  "\t\tif (preserveStartupPrompt !== true) await restoreChatInput(sessionStorage.getItem('chat-input'));")
    source = once(source,
                  "\t\tif ($config?.features?.main_unified_login && !prompt) { const guestDraft = consumeGuestDraft(); if (guestDraft) prompt = guestDraft; }",
                  """\t\t// 登录回跳只给空编辑器回填游客草稿，和原生草稿一样同步可见文字，不触发发送。
\t\tif ($config?.features?.main_unified_login && messageInput && !prompt && !$page.url.searchParams.get('q')) {
\t\t\tconst guestDraft = consumeGuestDraft();
\t\t\tif (guestDraft) {
\t\t\t\tprompt = guestDraft;
\t\t\t\tmessageInput.setText(guestDraft);
\t\t\t}
\t\t}""")
    source = once(source, "\t\tconst isSameOrigin = event.origin === window.origin;",
                  "\t\tif (homePreparing) return;\n\t\tconst isSameOrigin = event.origin === window.origin;")
    source = once(source, "\t\t\t\t\t{:else}\n\t\t\t\t\t\t<Navbar",
                  "\t\t\t\t\t{:else if !homePreparing}\n\t\t\t\t\t\t<Navbar")
    source = once(source, "\t): Promise<BridgeSubmission> => {\n\t\tif (embedded && onBeforeNoteSubmit)",
                  "\t): Promise<BridgeSubmission> => {\n\t\tif (homePreparing) return { status: 'rejected' };\n\t\tif (embedded && onBeforeNoteSubmit)")
    source = once(source, "\t\t\t\t\t\t\t\t<Placeholder\n\t\t\t\t\t\t\t\t\tchatId=",
                  "\t\t\t\t\t\t\t\t<Placeholder\n\t\t\t\t\t\t\t\t\tstartupState={homeInputState}\n\t\t\t\t\t\t\t\t\tstartupSendBlocked={gateFirstSend}\n\t\t\t\t\t\t\t\t\tchatId=")
    start = source.index("startupState={homeInputState}")
    head, tail = source[:start], source[start:]
    tail = once(tail, "saveDraft(data, getDraftChatId());",
                "// 等待期间保留草稿，用户点重试时不用等常规的保存防抖。\n\t\t\t\t\t\t\t\t\t\t\tsaveDraft(data, getDraftChatId(), !homePreparing);")
    tail = once(tail, "\n\t\t\t\t\t\t\t\t\t\tclearDraft(getDraftChatId());",
                "\n\t\t\t\t\t\t\t\t\t\tif (gateFirstSend) return;\n\t\t\t\t\t\t\t\t\t\tclearDraft(getDraftChatId());")
    return once(head + tail, "\t\t\t\t{#if !embedded}\n\t\t\t\t\t<ChatControls",
                "\t\t\t\t{#if !embedded && !homePreparing}\n\t\t\t\t\t<ChatControls")


def patch_placeholder(source):
    source = once(source, "\texport let chatId = '';",
                  "\texport let chatId = '';\n\texport let startupState: 'pending' | 'ready' | 'failed' = 'ready';\n\texport let startupSendBlocked = false;")
    source = once(source, "\t\t\t\t\t\t{chatId}\n\t\t\t\t\t\t{terminalContext}",
                  "\t\t\t\t\t\t{chatId}\n\t\t\t\t\t\t{startupState}\n\t\t\t\t\t\t{startupSendBlocked}\n\t\t\t\t\t\t{terminalContext}")
    return once(source, "<Suggestions suggestionPrompts={selectedSuggestionPrompts} inputValue={prompt} {onSelect} />",
                """<!-- 先保留原区域高度和品牌信息；有模型后才展示可点的示例。 -->
\t\t\t\t<Suggestions suggestionPrompts={startupState === 'ready' ? selectedSuggestionPrompts : []} inputValue={prompt} {onSelect} />""")


def patch_input(source):
    source = once(source, "\texport let chatId = '';",
                  """\texport let chatId = '';
\t// 已核账号可编辑文字；初始化前不发消息、不上传，也不开需要模型的菜单。
\texport let startupState: 'pending' | 'ready' | 'failed' = 'ready';
\texport let startupSendBlocked = false;
\t$: startupDraftOnly = startupState !== 'ready';""")
    source = once(source, "\tconst onDragOver = (e: DragEvent) => {\n\t\te.preventDefault();",
                  "\tconst onDragOver = (e: DragEvent) => {\n\t\te.preventDefault();\n\t\tif (startupDraftOnly) return;")
    source = once(source, "\tconst onDrop = async (e: DragEvent) => {\n\t\te.preventDefault();",
                  "\tconst onDrop = async (e: DragEvent) => {\n\t\te.preventDefault();\n\t\tif (startupDraftOnly) return;")
    source = once(source, "\tconst onKeyDown = (e: KeyboardEvent) => {",
                  "\tconst onKeyDown = (e: KeyboardEvent) => {\n\t\tif (startupDraftOnly) return;")
    source = once(source, "\t\tloaded = true;\n\n\t\twindow.setTimeout",
                  """\t\t// 编辑器插件只挂一次；等就绪后再允许模型、工具和命令建议，不销毁输入框。
\t\tsuggestions = suggestions.map((suggestion) => ({
\t\t\t...suggestion, allow: () => !startupDraftOnly
\t\t}));
\t\tloaded = true;

\t\twindow.setTimeout""")
    source = once(source, "on:submit|preventDefault={() => {\n\t\t\t\t\t\t\tdispatch('submit', prompt);",
                  "on:submit|preventDefault={() => {\n\t\t\t\t\t\t\tif (!startupDraftOnly && !startupSendBlocked) dispatch('submit', prompt);")
    source = once(source, "largeTextAsFile={($settings?.largeTextAsFile ?? false) && !shiftKey}",
                  "largeTextAsFile={!startupDraftOnly && ($settings?.largeTextAsFile ?? false) && !shiftKey}")
    source = once(source, "if (selectedModelIds.length === 0 || !selectedModelIds.at(0)) {",
                  "if (startupDraftOnly || selectedModelIds.length === 0 || !selectedModelIds.at(0)) {")
    source = once(source, "if (enterPressed) {",
                  "if (enterPressed && !startupDraftOnly && !startupSendBlocked) {")
    pad = "\t" * 14
    source = once(source, "on:paste={async (e) => {\n" + pad + "e = e.detail.event;",
                  "on:paste={async (e) => {\n" + pad + "if (startupDraftOnly) return;\n" + pad + "e = e.detail.event;")
    source = once(source,
                  '<div class=" flex justify-between mt-0.5 mb-2 mx-0.5 max-w-full" dir="ltr">',
                  '''{#if startupState === 'failed'}
\t\t\t\t\t\t\t\t<div class="px-2 py-1 text-xs text-gray-600 dark:text-gray-300" role="alert">
\t\t\t\t\t\t\t\t\t{$i18n.t('Initialization is temporarily unavailable.')}
\t\t\t\t\t\t\t\t\t<button type="button" class="underline" on:click={() => location.reload()}>{$i18n.t('Retry')}</button>
\t\t\t\t\t\t\t\t</div>
\t\t\t\t\t\t\t{:else if startupDraftOnly}
\t\t\t\t\t\t\t\t<div class="px-2 py-1 text-xs text-gray-500 dark:text-gray-400" role="status">{$i18n.t('Loading')}</div>
\t\t\t\t\t\t\t{/if}
\t\t\t\t\t\t\t<div class=" flex justify-between mt-0.5 mb-2 mx-0.5 max-w-full" dir="ltr" class:opacity-50={startupDraftOnly} inert={startupDraftOnly}>''')
    # 等待期间不显示启用的发送或语音按钮；启动结束后复用原表单与同一个编辑器。
    source = once(source,
                  "class=\"{!(prompt === '' && files.length === 0)",
                  "class=\"{!startupDraftOnly && !startupSendBlocked && !(prompt === '' && files.length === 0)")
    return once(source, "disabled={prompt === '' && files.length === 0}",
                "disabled={startupDraftOnly || startupSendBlocked || (prompt === '' && files.length === 0)}")


PATCHERS = {
    "src/routes/(app)/+layout.svelte": patch_layout,
    "src/routes/(app)/+page.svelte": patch_home,
    "src/lib/components/chat/Chat.svelte": patch_chat,
    "src/lib/components/chat/Placeholder.svelte": patch_placeholder,
    "src/lib/components/chat/MessageInput.svelte": patch_input,
}


def apply(root, check=False):
    """校验整套前后像后再写入隔离源码；不修改后端、依赖或旧叠加层。"""
    root = Path(root).resolve(strict=True)
    files = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["files"]
    if files.keys() != PATCHERS.keys():
        raise ValueError("home_startup_file_inventory_changed")
    updates = {}
    for relative, transform in PATCHERS.items():
        target = root / relative
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise ValueError("home_startup_invalid_path:" + relative)
        source = target.read_bytes()
        if hashlib.sha256(source).hexdigest() != files[relative]["before_sha256"]:
            raise ValueError("home_startup_baseline_changed:" + relative)
        result = transform(source.decode("utf-8")).encode("utf-8")
        if hashlib.sha256(result).hexdigest() != files[relative]["after_sha256"]:
            raise ValueError("home_startup_result_changed:" + relative)
        updates[target] = result
    if not check:
        for target, result in updates.items():
            target.write_bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    apply(args.root, args.check)

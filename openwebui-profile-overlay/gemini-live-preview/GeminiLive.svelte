<script lang="ts">
	import { onMount } from 'svelte';
	import { user } from '$lib/stores';
	import { AUDIO_API_BASE_URL } from '$lib/constants';
	import Camera from '$lib/components/icons/Camera.svelte';
	import { GeminiVideoCall, type GeminiCallState } from '$lib/utils/gemini-live';

	let preview: HTMLVideoElement;
	let call: GeminiVideoCall | undefined;
	let state: GeminiCallState = { phase: 'idle' };
	let hasPreview = false;
	let keySource: 'saved' | 'environment' | null = null;
	let keyReady = false;
	let keyBusy = false;
	let editingKey = false;
	let keyInput = '';
	let keyNotice = '';
	let keyError = '';
	const keyErrors: Record<string, string> = {
		gemini_live_admin_required: '请用 Chat 管理员账号重新登录。',
		gemini_live_invalid_key: '请检查并重新粘贴完整的 Gemini Key。',
		gemini_live_storage_unavailable: '服务器未启用持久配置或加密，未保存 Key。'
	};

	const stop = () => call?.stop();
	onMount(() => {
		if ($user?.role === 'admin') void updateKey('GET');
		// 离开路由、刷新或进入浏览器页面缓存时都停止采集，不在后台通话。
		window.addEventListener('pagehide', stop);
		return () => {
			window.removeEventListener('pagehide', stop);
			stop();
		};
	});

	async function updateKey(method: 'GET' | 'PUT' | 'DELETE') {
		if ($user?.role !== 'admin' || keyBusy || state.phase !== 'idle') return;
		keyBusy = true;
		keyError = keyNotice = '';
		const body = method === 'PUT' ? JSON.stringify({ key: keyInput }) : undefined;
		// Key 只随明确的保存请求发给同源 Chat，输入框随即清空，不回填旧值。
		keyInput = '';
		try {
			const response = await fetch(`${AUDIO_API_BASE_URL}/gemini-live/key`, {
				method, body, cache: 'no-store', signal: AbortSignal.timeout(8000),
				headers: { Authorization: `Bearer ${localStorage.getItem('token') ?? ''}`, ...(body ? { 'Content-Type': 'application/json' } : {}) }
			});
			const payload = await response.json();
			if (!response.ok) {
				keyError = keyErrors[payload?.detail] ?? (response.status === 401 || response.status === 403
					? '请用 Chat 管理员账号重新登录。' : 'Gemini Key 配置没有完成，请重试。');
				return;
			}
			if (payload.source !== null && payload.source !== 'saved' && payload.source !== 'environment') {
				keyError = '服务器未返回有效的 Key 配置状态。';
				return;
			}
			keySource = payload.source;
			keyReady = true;
			if (method === 'PUT') {
				editingKey = false;
				keyNotice = 'Key 已加密保存。';
			} else if (method === 'DELETE') {
				keyNotice = '已清除保存的 Key。';
			}
		} catch {
			keyError = '暂时无法确认 Key 配置状态，请重试。';
			if (method !== 'GET') keyReady = false;
		} finally {
			keyBusy = false;
		}
	}

	function start() {
		if ($user?.role !== 'admin' || !keyReady || !keySource || keyBusy) return;
		call ??= new GeminiVideoCall(preview, (next) => {
			state = next;
			if (next.phase === 'idle') hasPreview = false;
		});
		void call.start(localStorage.getItem('token'));
	}

	$: if ($user?.role !== 'admin' && state.phase !== 'idle') stop();
	$: isActive = state.phase === 'connected';
	$: phaseLabel = isActive ? '通话中' : state.phase === 'starting' ? '正在连接' : '未连接';
</script>

<svelte:head><title>Gemini 视频通话 · 平行线 Chat</title></svelte:head>

<div class="h-full min-w-0 flex-1 overflow-y-auto px-5 pb-8 pt-12 sm:px-8 sm:pt-16">
	<section class="mx-auto w-full max-w-2xl" aria-labelledby="gemini-live-title">
		<header class="mb-5">
			<p class="mb-2 text-xs font-medium text-gray-500 dark:text-gray-400">管理员试用 · Gemini 4 Live</p>
			<h1 id="gemini-live-title" class="text-2xl font-semibold tracking-tight sm:text-3xl">Gemini 视频通话</h1>
			<p class="mt-2 text-sm leading-relaxed text-gray-600 dark:text-gray-400">
				把摄像头对准一个物品，直接问它看到了什么。
			</p>
		</header>

		{#if $user?.role === 'admin'}
			<div class="mb-4 rounded-xl border border-gray-200 p-4 dark:border-gray-800">
				<div class="flex flex-wrap items-center justify-between gap-3 text-sm">
					<p>{keyReady ? keySource === 'saved' ? '已配置个人 Key' : keySource === 'environment' ? '使用本地启动配置' : '未配置 Gemini Key' : '配置状态暂不可用'}</p>
					{#if state.phase === 'idle'}
						{#if !keyReady && !keyBusy}
							<button type="button" class="rounded-lg px-2 py-1 underline" on:click={() => updateKey('GET')}>重新读取</button>
						{:else if keyReady}
							<button type="button" aria-expanded={editingKey} aria-controls="gemini-key-settings" disabled={keyBusy}
								class="rounded-lg px-2 py-1 underline disabled:opacity-50" on:click={() => { editingKey = !editingKey; keyInput = ''; }}>
								{editingKey ? '收起配置' : '配置 Gemini Key'}
							</button>
						{/if}
					{/if}
				</div>
				{#if editingKey && state.phase === 'idle'}
					<form id="gemini-key-settings" class="mt-3 space-y-2" on:submit|preventDefault={() => updateKey('PUT')}>
						<label for="gemini-api-key" class="block text-sm">Gemini API Key</label>
						<input id="gemini-api-key" type="password" autocomplete="off" spellcheck="false" maxlength="512"
							bind:value={keyInput} disabled={keyBusy} class="w-full rounded-lg border border-gray-300 bg-transparent px-3 py-2 text-sm dark:border-gray-700" />
						<p class="text-xs text-gray-600 dark:text-gray-400">仅保存在你的 Chat 账号下。保存或清除不会拨打 Gemini。</p>
						<div class="flex flex-wrap gap-2">
							<button type="submit" disabled={keyBusy || !keyInput.trim()} class="rounded-lg bg-gray-900 px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-gray-950">{keyBusy ? '处理中' : '保存 Key'}</button>
							{#if keySource === 'saved'}
								<button type="button" disabled={keyBusy} class="rounded-lg px-3 py-2 text-sm text-red-700 disabled:opacity-50 dark:text-red-300" on:click={() => updateKey('DELETE')}>清除已保存的 Key</button>
							{/if}
						</div>
					</form>
				{/if}
				{#if keyError}<p class="mt-2 text-sm text-red-700 dark:text-red-300" role="alert">{keyError}</p>{/if}
				{#if keyNotice}<p class="mt-2 text-sm" role="status">{keyNotice}</p>{/if}
			</div>
			<div class="overflow-hidden rounded-2xl border border-gray-200 dark:border-gray-800">
				<div class="relative flex aspect-video items-center justify-center bg-gray-50 dark:bg-gray-900">
					<video
						bind:this={preview}
						class="absolute inset-0 h-full w-full bg-black object-contain"
						class:invisible={!hasPreview}
						aria-label="本地摄像头预览"
						playsinline muted on:playing={() => (hasPreview = true)}
					></video>
					{#if !hasPreview}
						<div class="flex flex-col items-center gap-2 text-sm text-gray-500 dark:text-gray-400">
							<Camera className="size-6" />
							<span>{state.phase === 'starting' ? '正在打开摄像头' : '摄像头未开启'}</span>
						</div>
					{/if}
				</div>
				<div class="flex flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-5">
					<div class="flex items-center gap-2 text-sm" role="status">
						<span class="size-2 rounded-full {isActive ? 'bg-emerald-600 dark:bg-emerald-400' : 'bg-gray-400'}" aria-hidden="true"></span>
						{phaseLabel}
					</div>
					{#if state.phase === 'idle'}
					<button type="button" disabled={!keyReady || !keySource || keyBusy} class="rounded-xl bg-gray-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-gray-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-50 dark:bg-white dark:text-gray-950 dark:hover:bg-gray-200" on:click={start}>
							开始通话
						</button>
					{:else}
						<button type="button" class="rounded-xl bg-red-700 px-4 py-2.5 text-sm font-medium text-white hover:bg-red-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2" on:click={stop}>
							{isActive ? '挂断' : '取消连接'}
						</button>
					{/if}
				</div>
			</div>
			{#if state.message}
				<p class="mt-3 text-sm {state.error ? 'text-red-700 dark:text-red-300' : 'text-gray-600 dark:text-gray-400'}" role={state.error ? 'alert' : 'status'}>{state.message}</p>
			{/if}
			<p class="mt-3 text-xs leading-relaxed text-gray-600 dark:text-gray-400">
				每通最多 2 分钟。画面和声音直传 Google，平行线 Chat 不录制，也不保存到聊天记录。
			</p>
		{:else}
			<p class="rounded-xl border border-gray-200 p-4 text-sm dark:border-gray-800">此试用页仅供 Chat 管理员使用。</p>
		{/if}
	</section>
</div>

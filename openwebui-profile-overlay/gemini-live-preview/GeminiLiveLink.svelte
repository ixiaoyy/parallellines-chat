<script lang="ts">
	import { page } from '$app/stores';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Camera from '$lib/components/icons/Camera.svelte';
	import { mobile, showSidebar } from '$lib/stores';

	export let compact = false;
	$: current = $page.url.pathname === '/gemini-live';
</script>

<!-- 沿用侧栏折叠/展开样式；手机进入通话页时收起侧栏。 -->
<Tooltip
	content={compact ? 'Gemini 视频通话' : ''}
	className={compact ? 'flex justify-center' : 'px-1 flex text-gray-700 dark:text-gray-300'}
	placement="right"
>
	<a href="/gemini-live" aria-label="Gemini 视频通话" aria-current={current ? 'page' : undefined}
		on:click={() => { if ($mobile) showSidebar.set(false); }}
		class="group transition focus-visible:outline-2 focus-visible:outline-offset-[-2px] {compact
			? 'flex size-8 items-center justify-center rounded-lg'
			: 'grow flex items-center gap-2 rounded-xl px-2 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-900'} {current ? 'bg-gray-100 dark:bg-gray-900' : ''}"
	>
		{#if compact}
			<span class="flex size-[calc(30px*var(--app-text-scale,1))] items-center justify-center rounded-lg group-hover:bg-gray-100 dark:group-hover:bg-gray-900">
				<Camera className="size-4" />
			</span>
		{:else}
			<Camera className="size-4 shrink-0" />
			<span class="text-[0.8125rem] leading-5">Gemini 视频通话</span>
		{/if}
	</a>
</Tooltip>

<script lang="ts">
	import { getContext } from 'svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Users from '$lib/components/icons/Users.svelte';

	export let compact = false;
	const i18n = getContext('i18n');
	$: feedback = /^zh/i.test($i18n.language) ? '意见反馈' : 'Feedback';
</script>

<!-- 只打开多人聊天公开地址；保留当前对话，不转交 Chat 凭据或来源地址。 -->
<Tooltip
	content={compact ? $i18n.t('Chat Channels') : ''}
	className={compact ? 'flex justify-center' : 'px-1 flex text-gray-700 dark:text-gray-300'}
	placement="right"
>
	<a
		href="https://tavern.pingxingxian.space/"
		target="_blank"
		rel="noopener noreferrer"
		data-testid="chat-rooms-link"
		aria-label={$i18n.t('Chat Channels')}
		on:click={(event) => event.stopPropagation()}
		class="group transition focus-visible:outline-2 focus-visible:outline-offset-[-2px] {compact
			? 'flex size-8 items-center justify-center rounded-lg'
			: 'grow flex items-center gap-2 rounded-xl px-2 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-900'}"
	>
		{#if compact}
			<span class="flex size-[calc(30px*var(--app-text-scale,1))] items-center justify-center rounded-lg group-hover:bg-gray-100 dark:group-hover:bg-gray-900">
				<Users className="size-4" />
			</span>
		{:else}
			<Users className="size-4 shrink-0" />
			<span class="text-[0.8125rem] leading-5">{$i18n.t('Chat Channels')}</span>
		{/if}
	</a>
</Tooltip>

<!-- 固定来源，不携带当前会话地址、模型信息或凭据。 -->
<Tooltip content={compact ? feedback : ''} placement="right"
	className={compact ? 'flex justify-center' : 'px-1 flex text-gray-700 dark:text-gray-300'}>
	<a href="https://pingxingxian.space/feedback.html#chat" target="_blank" rel="noopener noreferrer"
		aria-label={feedback} on:click={(event) => event.stopPropagation()}
		class="flex items-center hover:bg-gray-100 dark:hover:bg-gray-900 {compact
			? 'size-8 justify-center rounded-lg' : 'grow gap-2 rounded-xl px-2 py-1.5'}">
		<svg class="size-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor"
			stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
			<path d="M6 4h12a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3h-7l-5 3v-3a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3ZM8 9h8m-8 4h5" />
		</svg>
		{#if !compact}<span class="text-[0.8125rem] leading-5">{feedback}</span>{/if}
	</a>
</Tooltip>

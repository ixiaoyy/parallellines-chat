import { AUDIO_API_BASE_URL } from '$lib/constants';

const MODEL = 'models/gemini-4-live';
const LIVE_URL = 'wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained';
const AUDIO_HZ = 24_000;
const CALL_MS = 120_000;
const MAX_PENDING_BYTES = 512 * 1024;
type Phase = 'idle' | 'starting' | 'connected';
export type GeminiCallState = { phase: Phase; message?: string; error?: boolean };

type Call = {
	abort: AbortController;
	context?: AudioContext;
	stream?: MediaStream;
	source?: MediaStreamAudioSourceNode;
	worklet?: AudioWorkletNode;
	socket?: WebSocket;
	timer?: ReturnType<typeof setTimeout>;
	frames?: ReturnType<typeof setInterval>;
	ready: boolean;
	framePending: boolean;
	turn: number;
	clearId: number;
	sentSamples: number;
	receivedSamples: number;
	queuedSamples: number;
};

type LiveEvent = {
	setupComplete?: object;
	goAway?: object;
	error?: { code?: number };
	serverContent?: {
		interrupted?: boolean;
		turnComplete?: boolean;
		modelTurn?: { parts?: { inlineData?: { mimeType?: string; data?: string } }[] };
	};
};

const tokenMessages: Record<string, string> = {
	gemini_live_not_configured: '还没有配置试用 Key，请先在页面上保存。',
	gemini_live_key_unreadable: '已保存的 Key 无法读取，请重新配置。',
	gemini_live_storage_unavailable: '服务器暂时无法读取加密配置。',
	gemini_live_rate_limit: 'Gemini 免费档已限流，请稍后再试。',
	gemini_live_access_rejected: 'Google 未授权本次调用。请核对 Key、项目验证和服务可用地区。',
	gemini_live_token_timeout: '请求试用令牌超时，请稍后再试。'
};

function base64(bytes: Uint8Array) {
	let binary = '';
	for (let offset = 0; offset < bytes.length; offset += 8192) {
		binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
	}
	return btoa(binary);
}

/** 将上游音频工作线程的 24 kHz PCM 按 3:2 重采样为 Gemini 的 16 kHz PCM。 */
function captureBase64(pcm: ArrayBuffer) {
	const input = new DataView(pcm);
	const output = new DataView(new ArrayBuffer((pcm.byteLength / 6) * 4));
	for (let from = 0, to = 0; from + 5 < input.byteLength; from += 6, to += 4) {
		const left = input.getInt16(from, true);
		const mid = input.getInt16(from + 2, true);
		const right = input.getInt16(from + 4, true);
		output.setInt16(to, Math.round((2 * left + mid) / 3), true);
		output.setInt16(to + 2, Math.round((mid + 2 * right) / 3), true);
	}
	return base64(new Uint8Array(output.buffer));
}

/** 管理一通本地试用的视频通话；仅在握手完成后发送设备数据。 */
export class GeminiVideoCall {
	private call?: Call;

	constructor(private preview: HTMLVideoElement, private change: (state: GeminiCallState) => void) {}

	async start(accountToken: string | null) {
		if (this.call) return;
		const call: Call = {
			abort: new AbortController(), ready: false, framePending: false, turn: 0,
			clearId: 0, sentSamples: 0, receivedSamples: 0, queuedSamples: 0
		};
		this.call = call;
		this.change({ phase: 'starting' });
		let openingDevices = true;
		try {
			if (!navigator.mediaDevices?.getUserMedia) {
				this.stop('此浏览器环境无法使用摄像头和麦克风。请用 localhost 或 HTTPS 打开。', true);
				return;
			}
			const context = new AudioContext({ sampleRate: AUDIO_HZ });
			call.context = context;
			if (!context.audioWorklet || context.sampleRate !== AUDIO_HZ) {
				this.stop('浏览器不支持试用所需的 24 kHz 音频处理。', true);
				return;
			}
			await context.resume();
			if (this.call !== call) return;
			const stream = await navigator.mediaDevices.getUserMedia({
				audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
				video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: { ideal: 'environment' } }
			});
			// 取消请求时浏览器可能仍在显示权限提示，迟到的媒体流不能进入新会话。
			if (this.call !== call) {
				stream.getTracks().forEach((track) => track.stop());
				return;
			}
			call.stream = stream;
			for (const track of stream.getTracks()) track.addEventListener('ended', () => {
				if (this.call === call) this.stop('摄像头或麦克风已断开。', true);
			}, { once: true });
			this.preview.srcObject = stream;
			await this.preview.play();
			await context.audioWorklet.addModule(new URL('./realtime-audio.js', import.meta.url));
			if (this.call !== call) return;
			call.worklet = new AudioWorkletNode(context, 'realtime-audio', { outputChannelCount: [1] });
			call.source = context.createMediaStreamSource(stream);
			call.source.connect(call.worklet);
			call.worklet.connect(context.destination);
			call.worklet.port.onmessage = ({ data }) => {
				if (this.call !== call || !call.ready) return;
				if (data.type === 'input') {
					this.send(call, { realtimeInput: { audio: { mimeType: 'audio/pcm;rate=16000', data: captureBase64(data.pcm) } } });
				} else if (data.type === 'playback' && data.clearId === call.clearId) {
					call.receivedSamples = data.received;
					call.queuedSamples = data.queued;
				}
			};
			openingDevices = false;
			// 权限确认后才申请令牌。握手和令牌接口共用 12 秒截止，不做自动重试。
			call.timer = setTimeout(() => this.stop('连接 Gemini 超时，请重试。', true), 12_000);
			const result = await fetch(`${AUDIO_API_BASE_URL}/gemini-live/token`, {
				method: 'POST', cache: 'no-store', signal: call.abort.signal,
				headers: accountToken ? { Authorization: `Bearer ${accountToken}` } : {}
			});
			const payload = await result.json();
			if (this.call !== call) return;
			if (!result.ok) {
				const reason = result.status === 401 || result.status === 403
					? '请用 Chat 管理员账号登录后重试。'
					: tokenMessages[payload?.detail] ?? '申请 Gemini 试用令牌失败，请稍后重试。';
				this.stop(reason, true);
				return;
			}
			if (typeof payload.token !== 'string' || !payload.token ||
				!Number.isFinite(payload.expiresAt) || payload.expiresAt <= Date.now()) {
				this.stop('Chat 后端未返回有效的试用令牌。', true);
				return;
			}
			const url = new URL(LIVE_URL);
			url.searchParams.set('access_token', payload.token);
			const socket = new WebSocket(url);
			call.socket = socket;
			socket.binaryType = 'arraybuffer';
			socket.onopen = () => this.send(call, { setup: { model: MODEL, generationConfig: { responseModalities: ['AUDIO'] } } });
			socket.onmessage = ({ data }) => {
				if (this.call !== call) return;
				try {
					const event: LiveEvent = JSON.parse(typeof data === 'string' ? data : new TextDecoder().decode(data));
					this.receive(call, event, payload.expiresAt);
				} catch {
					this.stop('Gemini 返回了无法读取的通话数据，已挂断。', true);
				}
			};
			socket.onerror = () => this.stop('无法连接 Gemini。请检查网络及服务可用地区。', true);
			socket.onclose = () => this.stop('Gemini 连接已断开，可以手动重试。', true);
		} catch (error) {
			if (this.call !== call) return;
			this.stop(openingDevices
				? error instanceof DOMException && error.name === 'NotAllowedError'
					? '未授权摄像头或麦克风。在浏览器中允许后再试。'
					: '无法启动摄像头或麦克风。请检查设备是否可用或被占用。'
				: '连接失败。请检查 Chat 和 Gemini 的连接后重试。', true);
		}
	}

	private send(call: Call, event: object) {
		if (this.call !== call || call.socket?.readyState !== WebSocket.OPEN) return;
		if (call.socket.bufferedAmount >= MAX_PENDING_BYTES) {
			this.stop('音视频发送积压，已挂断。请检查网络后重试。', true);
			return;
		}
		call.socket.send(JSON.stringify(event));
	}

	private receive(call: Call, event: LiveEvent, expiresAt: number) {
		if (event.error) {
			this.stop(event.error.code === 429 ? tokenMessages.gemini_live_rate_limit : 'Gemini 未能处理本次通话，已挂断。', true);
			return;
		}
		if (event.goAway) {
			this.stop('Gemini 已结束本通试用，可以重新拨打。');
			return;
		}
		if (event.setupComplete && !call.ready) {
			const timeLeft = Math.min(CALL_MS, expiresAt - Date.now());
			if (timeLeft <= 0) {
				this.stop('本通试用令牌已到期，请重新拨打。');
				return;
			}
			clearTimeout(call.timer);
			call.timer = setTimeout(() => this.stop('已到单次试用时限，可以重新拨打。'), timeLeft);
			call.ready = true;
			call.worklet?.port.postMessage({ type: 'capture', enabled: true });
			const frame = document.createElement('canvas');
			void this.captureFrame(call, frame);
			call.frames = setInterval(() => void this.captureFrame(call, frame), 1000);
			this.change({ phase: 'connected' });
		}
		const content = event.serverContent;
		if (!call.ready || !content || !call.worklet) return;
		if (content.interrupted) {
			// 插话时立即清除已排队但没播的语音，丢弃本次被取消的输出。
			call.worklet.port.postMessage({ type: 'clear', id: ++call.clearId });
			call.queuedSamples = 0;
			call.receivedSamples = call.sentSamples;
			call.turn++;
			return;
		}
		for (const part of content.modelTurn?.parts ?? []) {
			const audio = part.inlineData;
			if (!audio?.mimeType?.startsWith('audio/pcm') || !audio.data) continue;
			const raw = atob(audio.data);
			if (raw.length % 2) throw new Error('Invalid PCM frame');
			const samples = new Float32Array(raw.length / 2);
			if (samples.length + call.queuedSamples + call.sentSamples - call.receivedSamples > AUDIO_HZ * 30) {
				this.stop('语音播放积压，已挂断。请重试。', true);
				return;
			}
			for (let i = 0; i < samples.length; i++) {
				const value = raw.charCodeAt(i * 2) | (raw.charCodeAt(i * 2 + 1) << 8);
				samples[i] = ((value << 16) >> 16) / 32768;
			}
			call.sentSamples += samples.length;
			call.worklet.port.postMessage({ type: 'audio', samples, response_id: `turn-${call.turn}`,
				item_id: `turn-${call.turn}`, content_index: 0 }, [samples.buffer]);
		}
		if (content.turnComplete) call.worklet.port.postMessage({ type: 'done', response_id: `turn-${call.turn++}` });
	}

	private async captureFrame(call: Call, frame: HTMLCanvasElement) {
		if (this.call !== call || call.framePending || !this.preview.videoWidth) return;
		call.framePending = true;
		try {
			// 维持宽高比例、长边不超过 640 像素，每秒最多附一帧，不保留历史图片。
			const scale = Math.min(1, 640 / Math.max(this.preview.videoWidth, this.preview.videoHeight));
			frame.width = Math.max(1, Math.round(this.preview.videoWidth * scale));
			frame.height = Math.max(1, Math.round(this.preview.videoHeight * scale));
			const context = frame.getContext('2d');
			if (!context) throw new Error('Canvas unavailable');
			context.drawImage(this.preview, 0, 0, frame.width, frame.height);
			const jpeg = await new Promise<Blob | null>((resolve) => frame.toBlob(resolve, 'image/jpeg', 0.75));
			if (!jpeg) throw new Error('Frame unavailable');
			const bytes = new Uint8Array(await jpeg.arrayBuffer());
			this.send(call, { realtimeInput: { video: { mimeType: 'image/jpeg', data: base64(bytes) } } });
		} catch {
			if (this.call === call) this.stop('无法读取摄像头画面，已挂断。', true);
		} finally {
			call.framePending = false;
		}
	}

	/** 挂断、离开页面和失败走同一出口；不能留下设备占用或后台串流。 */
	stop(message?: string, error = false) {
		const call = this.call;
		if (!call) return;
		this.call = undefined;
		clearTimeout(call.timer);
		clearInterval(call.frames);
		call.abort.abort();
		if (call.socket) {
			call.socket.onopen = call.socket.onmessage = call.socket.onclose = call.socket.onerror = null;
			call.socket.close();
		}
		if (call.worklet) {
			call.worklet.port.onmessage = null;
			call.worklet.port.close();
			call.worklet.disconnect();
		}
		call.source?.disconnect();
		call.stream?.getTracks().forEach((track) => track.stop());
		this.preview.srcObject = null;
		if (call.context && call.context.state !== 'closed') void call.context.close();
		this.change({ phase: 'idle', message, error });
	}
}

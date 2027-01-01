// Bounded body reading and edge-verified signed /files/<output_id> links,
// keeping FILE_KEY inside the Worker rather than the container environment.

export const FILE_LINK_SECONDS = 24 * 3600;
export const MAX_FORM_BYTES = 32 * 1024;
export const MAX_METADATA_BYTES = 32 * 1024;

const enc = new TextEncoder();

export class BodyTooLargeError extends Error {
	constructor(maxBytes: number) {
		super(`Body exceeds ${maxBytes} bytes`);
	}
}

export async function readStreamText(body: ReadableStream<Uint8Array> | null, contentLength: string | null, maxBytes: number): Promise<string> {
	if (contentLength !== null) {
		const declared = Number(contentLength);
		if (Number.isFinite(declared) && declared > maxBytes) throw new BodyTooLargeError(maxBytes);
	}
	if (!body) return "";
	const reader = body.getReader();
	const chunks: Uint8Array[] = [];
	let total = 0;
	try {
		while (true) {
			const { done, value } = await reader.read();
			if (done) break;
			if (!value) continue;
			total += value.byteLength;
			if (total > maxBytes) {
				await reader.cancel().catch(() => {});
				throw new BodyTooLargeError(maxBytes);
			}
			chunks.push(value);
		}
	} finally {
		reader.releaseLock();
	}
	const merged = new Uint8Array(total);
	let offset = 0;
	for (const c of chunks) {
		merged.set(c, offset);
		offset += c.byteLength;
	}
	return new TextDecoder().decode(merged);
}

export function readBodyText(request: Request, maxBytes = MAX_FORM_BYTES): Promise<string> {
	return readStreamText(request.body, request.headers.get("Content-Length"), maxBytes);
}

export async function readResponseJson<T = unknown>(resp: Response, maxBytes = MAX_METADATA_BYTES): Promise<T> {
	const text = await readStreamText(resp.body, resp.headers.get("Content-Length"), maxBytes);
	return JSON.parse(text) as T;
}

function toHex(bytes: ArrayBuffer): string {
	return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
}

function fromHex(hex: string): Uint8Array | null {
	if (!/^[0-9a-f]{64}$/i.test(hex)) return null;
	const out = new Uint8Array(32);
	for (let i = 0; i < 32; i++) {
		out[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
	}
	return out;
}

async function importFileKey(fileKey: string, usages: ("sign" | "verify")[]): Promise<CryptoKey | null> {
	if (!fileKey || fileKey.length < 32) return null;
	return crypto.subtle.importKey("raw", enc.encode(fileKey), { name: "HMAC", hash: "SHA-256" }, false, usages);
}

export async function signFileLink(outputId: string, exp: number, fileKey: string): Promise<string | null> {
	const key = await importFileKey(fileKey, ["sign"]);
	if (!key) return null;
	const mac = await crypto.subtle.sign("HMAC", key, enc.encode(`${outputId}.${exp}`));
	return toHex(mac);
}

export async function signedFileUrl(
	publicOrigin: string,
	outputId: string,
	fileKey: string,
	seconds = FILE_LINK_SECONDS,
	nowSec = Math.floor(Date.now() / 1000),
): Promise<string | null> {
	const exp = Math.floor(nowSec + seconds);
	const sig = await signFileLink(outputId, exp, fileKey);
	if (!sig) return null;
	return `${publicOrigin.replace(/\/+$/, "")}/files/${encodeURIComponent(outputId)}?exp=${exp}&sig=${sig}`;
}

export async function verifyFileLink(
	outputId: string,
	expRaw: string | null,
	sigRaw: string | null,
	fileKey: string,
	nowSec = Math.floor(Date.now() / 1000),
): Promise<boolean> {
	if (!outputId || !expRaw || !sigRaw || !/^\d+$/.test(expRaw)) return false;
	const exp = Number(expRaw);
	if (!Number.isSafeInteger(exp) || exp < nowSec) return false;
	const sigBytes = fromHex(sigRaw);
	if (!sigBytes) return false;
	const key = await importFileKey(fileKey, ["verify"]);
	if (!key) return false;
	return crypto.subtle.verify("HMAC", key, sigBytes, enc.encode(`${outputId}.${expRaw}`));
}

export function safeAttachmentFilename(filename: string): string {
	return filename.replace(/[^A-Za-z0-9 ._()-]+/g, "_").trim() || "file";
}

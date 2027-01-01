// The one hosted server: a Durable Object that runs the container
// (cloudflare/container/Dockerfile: the app with many shows on port 8080,
// the MCP server on 8081, headless Chromium for the exports).
//
// The container has no Internet access. Its two ways out are virtual hosts
// the Worker answers, so it holds no database or bucket credentials:
//   http://store.lrd/query   SQL on D1 (src/show_store.py D1Store)
//   http://files.lrd/<key>   files in R2 (src/show_jobs.py GatewayBlobs)

import { DurableObject, WorkerEntrypoint } from "cloudflare:workers";

export interface Env {
	LRD_SERVER: DurableObjectNamespace<LrdServer>;
	DB: D1Database;
	FILES: R2Bucket;
	MCP_ORIGIN: string;
	EDITOR_ORIGIN: string;
	ALLOWED_EMAIL_DOMAINS: string;
	TRUSTED_ISSUERS: string;
	ACCESS_TEAM_DOMAIN: string;
	ACCESS_AUD_MCP: string;
	ACCESS_AUD_EDITOR: string;
	INSTANCE_TYPE?: string;
	TOKEN_SECRET: string;
	FILE_KEY: string;
}

export const APP_PORT = 8080;
export const MCP_PORT = 8081;
// Stop the container after this long with no request. Shows are written to
// D1 every few seconds and on shutdown, so stopping loses nothing.
// An open editor page's socket counts as use; a page nobody touches for ten
// minutes lets it go (src/static/js/app-server-link.js).
const INACTIVITY_TIMEOUT_MS = 10 * 60 * 1000;
// Header the Worker uses to say which container port a request is for.
export const PORT_HEADER = "x-lrd-port";

export class StoreGateway extends WorkerEntrypoint<Env> {
	async fetch(request: Request): Promise<Response> {
		const url = new URL(request.url);
		if (request.method !== "POST" || url.pathname !== "/query") return new Response("Not found", { status: 404 });
		const { sql, params } = (await request.json()) as { sql: string; params?: unknown[] };
		// The show tables only: sign-in records are the Worker's.
		if (typeof sql !== "string" || /oauth_/i.test(sql)) return Response.json({ error: "refused" }, { status: 403 });
		try {
			const result = await this.env.DB.prepare(sql)
				.bind(...(params ?? []))
				.all();
			return Response.json({ rows: result.results ?? [] });
		} catch (e) {
			return Response.json({ error: (e as Error).message }, { status: 500 });
		}
	}
}

export class FileGateway extends WorkerEntrypoint<Env> {
	async fetch(request: Request): Promise<Response> {
		const key = decodeURIComponent(new URL(request.url).pathname.slice(1));
		if (!key || key.split("/").includes("..")) return new Response("Bad key", { status: 400 });
		if (request.method === "PUT") {
			await this.env.FILES.put(key, request.body, {
				httpMetadata: { contentType: request.headers.get("Content-Type") || "application/octet-stream" },
			});
			return new Response(null, { status: 204 });
		}
		if (request.method === "GET") {
			const obj = await this.env.FILES.get(key);
			if (!obj) return new Response("Not found", { status: 404 });
			return new Response(obj.body, { headers: { "Content-Type": obj.httpMetadata?.contentType || "application/octet-stream" } });
		}
		return new Response("Method not allowed", { status: 405 });
	}
}

export class LrdServer extends DurableObject<Env> {
	private starting: Promise<void> | undefined;
	private monitoring: Promise<void> | undefined;
	private failure: string | undefined;

	constructor(ctx: DurableObjectState, env: Env) {
		super(ctx, env);
		const container = ctx.container!;
		if (container.running) {
			void ctx.blockConcurrencyWhile(() => container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS));
			this.observeExit();
		}
	}

	async fetch(request: Request): Promise<Response> {
		this.starting ??= this.startAndWait().finally(() => {
			this.starting = undefined;
		});
		await this.starting;
		const port = Number(request.headers.get(PORT_HEADER)) === MCP_PORT ? MCP_PORT : APP_PORT;
		const url = new URL(request.url);
		// The host stays the public one: the app refuses a request whose Host
		// is not its own or whose Origin is another site (LRD_PUBLIC_HOSTS).
		url.protocol = "http:";
		const forwarded = new Request(url, request);
		forwarded.headers.delete(PORT_HEADER);
		return this.ctx.container!.getTcpPort(port).fetch(forwarded);
	}

	private async startAndWait(): Promise<void> {
		const container = this.ctx.container!;
		const exports = (this.ctx as any).exports;
		// Intercepts last until the container stops: set them on every start.
		await container.interceptOutboundHttp("store.lrd", exports.StoreGateway({ props: {} }));
		await container.interceptOutboundHttp("files.lrd", exports.FileGateway({ props: {} }));
		this.failure = undefined;
		if (!container.running) {
			container.start({
				image: (container as any).images.base,
				instance: this.env.INSTANCE_TYPE || "standard-2",
				enableInternet: false,
				env: {
					LRD_STORE: "d1:http://store.lrd",
					LRD_OUTPUTS: "r2:http://files.lrd",
					LRD_FILE_KEY: this.env.FILE_KEY,
					LRD_PUBLIC_URL: this.env.MCP_ORIGIN,
					LRD_PUBLIC_HOSTS: new URL(this.env.EDITOR_ORIGIN).hostname,
				},
			} as any);
		}
		this.observeExit();
		await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);
		// Ready when the app answers; the MCP server starts before it.
		const port = container.getTcpPort(APP_PORT);
		let lastError: unknown;
		for (let attempt = 0; attempt < 300; attempt++) {
			if (this.failure) throw new Error(`The LED Raster Designer container failed to start: ${this.failure}`);
			try {
				const resp = await port.fetch("http://localhost/api/version", { signal: AbortSignal.timeout(2000) });
				await resp.body?.cancel();
				if (resp.ok) return;
				lastError = new Error(`status ${resp.status}`);
			} catch (e) {
				lastError = e;
			}
			await scheduler.wait(200);
		}
		// In the message, not as a cause: a cause is lost on the way to the Worker.
		throw new Error(`The LED Raster Designer container did not start (running: ${container.running}): ${lastError}`);
	}

	// Log why the container stopped: a failed start shows up only here.
	private observeExit() {
		if (this.monitoring) return;
		this.monitoring = this.ctx
			.container!.monitor()
			.then(() => console.log("The container stopped"))
			.catch((e) => {
				this.failure = String(e);
				console.error("The container failed:", this.failure);
			})
			.finally(() => {
				this.monitoring = undefined;
			});
		this.ctx.waitUntil(this.monitoring);
	}
}

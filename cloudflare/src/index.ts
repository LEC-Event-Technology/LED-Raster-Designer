// The Worker in front of the hosted LED Raster Designer.
//
// Two host names, one server:
//   MCP_ORIGIN (lrd-mcp.example.com)  Claude's connector: OAuth discovery,
//       /authorize (behind Cloudflare Access), /token, /mcp (bearer token),
//       /files/<id> (signed download links, checked by the container).
//   EDITOR_ORIGIN (lrd.example.com)   the app in a browser for techs, all of
//       it behind Cloudflare Access (Google, LEC accounts).
//
// The container trusts the X-LRD-User header for who did what, so the
// Worker always removes any copy a client sent and sets its own.

import { accessEmail } from "./access";
import { BodyTooLargeError, MAX_FORM_BYTES, readBodyText, safeAttachmentFilename, verifyFileLink } from "./files";
import {
	OAuthError,
	authServerMetadata,
	checkAuthorize,
	emailAllowed,
	issueCode,
	openRequest,
	protectedResourceMetadata,
	sealRequest,
	token,
	verifyAccessToken,
	type AuthorizeRequest,
	type Fetch,
	type OAuthConfig,
} from "./oauth";
import { answerStanding } from "./mcp-standing";
import { MCP_PORT, PORT_HEADER, type Env } from "./server";
import { D1OAuthStore } from "./store";

export { FileGateway, LrdServer, StoreGateway } from "./server";

const USER_HEADER = "X-LRD-User";
const ACCESS_TOKEN_SECONDS = 3600;
// The one server object. It keeps nothing (shows are in D1, files in R2), so
// a new name is a safe way to replace one that is stuck.
const SERVER_NAME = "lrd-2";

export function config(env: Env): OAuthConfig {
	const list = (s: string | undefined) =>
		(s || "")
			.split(",")
			.map((x) => x.trim())
			.filter(Boolean);
	if (!env.TOKEN_SECRET || env.TOKEN_SECRET.length < 32) throw new Error("TOKEN_SECRET is not set (32+ characters)");
	return {
		issuer: env.MCP_ORIGIN,
		resource: `${env.MCP_ORIGIN}/mcp`,
		trustedIssuers: list(env.TRUSTED_ISSUERS),
		allowedDomains: list(env.ALLOWED_EMAIL_DOMAINS),
		tokenSecret: env.TOKEN_SECRET,
		accessTokenSeconds: ACCESS_TOKEN_SECONDS,
	};
}

const fetcher: Fetch = (input, init) => fetch(input, init);

function json(body: unknown, status = 200, headers: Record<string, string> = {}) {
	return Response.json(body, { status, headers: { "Cache-Control": "no-store", ...headers } });
}

function oauthError(e: OAuthError) {
	return json({ error: e.code, error_description: e.description }, e.code === "invalid_client" ? 401 : e.status);
}

function toServer(request: Request, env: Env, user: string | null, port?: number) {
	const headers = new Headers(request.headers);
	headers.delete(USER_HEADER);
	headers.delete(PORT_HEADER);
	headers.delete("Authorization");
	headers.delete("Cf-Access-Jwt-Assertion");
	if (user) headers.set(USER_HEADER, user);
	if (port) headers.set(PORT_HEADER, String(port));
	return env.LRD_SERVER.getByName(SERVER_NAME).fetch(new Request(request, { headers }));
}

export default {
	async fetch(request: Request, env: Env): Promise<Response> {
		const url = new URL(request.url);
		try {
			if (url.origin === env.MCP_ORIGIN) return await mcpHost(request, url, env);
			if (url.origin === env.EDITOR_ORIGIN) return await editorHost(request, env);
			return new Response("Not found", { status: 404 });
		} catch (e) {
			if (e instanceof OAuthError) return oauthError(e);
			console.error(e);
			return json({ error: "server_error", error_description: "Something went wrong on the server." }, 500);
		}
	},
} satisfies ExportedHandler<Env>;

// ── lrd-mcp.example.com ─────────────────────────────────────────────────────

async function mcpHost(request: Request, url: URL, env: Env): Promise<Response> {
	const cfg = config(env);
	const path = url.pathname;
	if (path === "/.well-known/oauth-protected-resource" || path === "/.well-known/oauth-protected-resource/mcp") {
		return json(protectedResourceMetadata(cfg));
	}
	if (path === "/.well-known/oauth-authorization-server") return json(authServerMetadata(cfg));
	if (path === "/token" && request.method === "POST") {
		let rawBody: string;
		try {
			rawBody = await readBodyText(request, MAX_FORM_BYTES);
		} catch (e) {
			if (e instanceof BodyTooLargeError) {
				return json({ error: "invalid_request", error_description: "Request body is too large." }, 413);
			}
			throw e;
		}
		const form = new URLSearchParams(rawBody);
		try {
			return json(await token(form, cfg, new D1OAuthStore(env.DB), fetcher));
		} catch (e) {
			if (e instanceof OAuthError) return oauthError(e);
			throw e;
		}
	}
	if (path === "/authorize") return authorize(request, url, env, cfg);
	if (path === "/mcp" || path.startsWith("/mcp/")) {
		const bearer = /^Bearer\s+(.+)$/i.exec(request.headers.get("Authorization") || "")?.[1];
		const email = bearer ? await verifyAccessToken(bearer, cfg) : null;
		if (!email) {
			return json({ error: "invalid_token", error_description: "Sign in to use this server." }, 401, {
				"WWW-Authenticate": `Bearer resource_metadata="${env.MCP_ORIGIN}/.well-known/oauth-protected-resource", scope="lrd"`,
			});
		}
		const answer = await answerStanding(request);
		if (answer instanceof Response) return answer;
		return toServer(answer, env, email, MCP_PORT);
	}
	if (path.startsWith("/files/") && request.method === "GET") {
		return serveSignedFile(path.slice("/files/".length), url.searchParams, env);
	}
	return new Response("Not found", { status: 404 });
}

async function serveSignedFile(rawId: string, params: URLSearchParams, env: Env): Promise<Response> {
	let outputId: string;
	try {
		outputId = decodeURIComponent(rawId);
	} catch {
		return json({ ok: false, error: "This link is not valid or has expired." }, 403);
	}
	if (!outputId || outputId.includes("/") || !(await verifyFileLink(outputId, params.get("exp"), params.get("sig"), env.FILE_KEY))) {
		return json({ ok: false, error: "This link is not valid or has expired." }, 403);
	}
	const row = await env.DB.prepare("SELECT filename, mime, blob_key FROM outputs WHERE id = ?")
		.bind(outputId)
		.first<{ filename: string; mime: string; blob_key: string }>();
	const obj = row ? await env.FILES.get(row.blob_key) : null;
	if (!row || !obj) {
		return json({ ok: false, error: "No such file." }, 404);
	}
	return new Response(obj.body, {
		status: 200,
		headers: {
			"Content-Type": row.mime || obj.httpMetadata?.contentType || "application/octet-stream",
			"Content-Disposition": `attachment; filename="${safeAttachmentFilename(row.filename)}"`,
			"X-Content-Type-Options": "nosniff",
			"Cache-Control": "private, no-store",
			"Referrer-Policy": "no-referrer",
		},
	});
}

async function authorize(request: Request, url: URL, env: Env, cfg: OAuthConfig): Promise<Response> {
	const email = await accessEmail(request, env.ACCESS_TEAM_DOMAIN, env.ACCESS_AUD_MCP, fetcher);
	if (!email || !emailAllowed(email, cfg)) {
		return page("Sign in with your LEC account", "<p>This sign-in is for LEC Google accounts. Open it again from Claude and sign in with your LEC email.</p>", 403);
	}
	if (request.method === "POST") {
		const site = (request.headers.get("Sec-Fetch-Site") || "").toLowerCase();
		const origin = request.headers.get("Origin");
		if (site === "cross-site" || (origin !== null && origin !== env.MCP_ORIGIN)) {
			return page("Sign-in request refused", "<p>Cross-origin consent submissions are not allowed. Start again from Claude.</p>", 403);
		}
		let rawBody: string;
		try {
			rawBody = await readBodyText(request, MAX_FORM_BYTES);
		} catch (e) {
			if (e instanceof BodyTooLargeError) return page("Sign-in request refused", "<p>Request body is too large.</p>", 413);
			throw e;
		}
		const form = new URLSearchParams(rawBody);
		const req = await openRequest(String(form.get("request") || ""), email, cfg);
		if (form.get("decision") !== "allow") return Response.redirect(errorRedirect(req, "access_denied", "The user said no.", cfg), 302);
		return Response.redirect(await issueCode(req, email, cfg, new D1OAuthStore(env.DB)), 302);
	}
	let req: AuthorizeRequest;
	try {
		req = await checkAuthorize(url.searchParams, cfg, fetcher);
	} catch (e) {
		const redirect = (e as any).redirect;
		if (e instanceof OAuthError && redirect) {
			return Response.redirect(errorRedirect({ redirect_uri: redirect, state: (e as any).state } as AuthorizeRequest, e.code, e.description, cfg), 302);
		}
		if (e instanceof OAuthError) return page("This sign-in link is not valid", `<p>${esc(e.description)}</p>`, 400);
		throw e;
	}
	const sealed = await sealRequest(req, email, cfg);
	const to = new URL(req.redirect_uri);
	const loopback = to.hostname === "localhost" || to.hostname === "127.0.0.1" || to.hostname === "[::1]";
	return page(
		"Connect LED Raster Designer",
		`<p><b>${esc(req.client_name || req.client_id)}</b> asks to use LED Raster Designer as <b>${esc(email)}</b>: to read and change shows and make their paperwork.</p>
<p>You will go back to <b>${esc(to.host)}</b>.${loopback ? " That is a program on your own computer, such as Claude Code. Allow it only if you just started this sign-in." : ""}</p>
<form method="post">
<input type="hidden" name="request" value="${esc(sealed)}">
<button name="decision" value="allow">Allow</button>
<button name="decision" value="deny" class="secondary">Cancel</button>
</form>`,
	);
}

function errorRedirect(req: AuthorizeRequest, code: string, description: string, cfg: OAuthConfig) {
	const back = new URL(req.redirect_uri);
	back.searchParams.set("error", code);
	back.searchParams.set("error_description", description);
	if (req.state) back.searchParams.set("state", req.state);
	back.searchParams.set("iss", cfg.issuer);
	return back.toString();
}

function esc(s: string) {
	return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}

function page(title: string, body: string, status = 200) {
	return new Response(
		`<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)}</title>
<style>body{font-family:system-ui,sans-serif;max-width:32rem;margin:4rem auto;padding:0 1rem;color:#111}
h1{font-size:1.3rem}button{font:inherit;padding:.5rem 1.2rem;margin-right:.5rem;border-radius:6px;border:1px solid #111;background:#111;color:#fff;cursor:pointer}
button.secondary{background:#fff;color:#111}</style></head>
<body><h1>${esc(title)}</h1>${body}</body></html>`,
		{ status, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'" } },
	);
}

// ── lrd.example.com ─────────────────────────────────────────────────────────

async function editorHost(request: Request, env: Env): Promise<Response> {
	const cfg = config(env);
	const email = await accessEmail(request, env.ACCESS_TEAM_DOMAIN, env.ACCESS_AUD_EDITOR, fetcher);
	if (!email || !emailAllowed(email, cfg)) {
		return page("Sign in with your LEC account", "<p>LED Raster Designer is for LEC Google accounts.</p>", 403);
	}
	return toServer(request, env, email);
}

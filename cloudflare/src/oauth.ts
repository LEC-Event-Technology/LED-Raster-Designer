// The OAuth authorization server for the hosted MCP server.
//
// Claude connects in one of two ways (claude.com/docs/connectors/building):
//
//  - Auto-connect (Enterprise Managed Auth): Claude POSTs a signed identity
//    assertion (an ID-JAG, issued by Claude for LEC's Claude organization)
//    to /token with the jwt-bearer grant. We check it against the issuer
//    URL the Owner registered (TRUSTED_ISSUERS) and the LEC email domain,
//    and answer with a one-hour access token. No refresh token.
//  - Interactive sign-in: /authorize behind Cloudflare Access (Google),
//    a consent page, then the authorization_code grant with PKCE, and
//    rotating refresh tokens.
//
// Claude is a public client identified by its Client ID Metadata Document
// (CIMD): the client_id is the document's URL. Access tokens are HS256
// JWTs signed with TOKEN_SECRET; codes and refresh tokens are random and
// stored only as hashes.

import {
	SignJWT,
	createLocalJWKSet,
	decodeProtectedHeader,
	errors as joseErrors,
	jwtVerify,
	type JSONWebKeySet,
	type JWTPayload,
} from "jose";
import { MAX_METADATA_BYTES, readResponseJson } from "./files";

export const JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer";
export const SCOPE = "lrd";
const CODE_SECONDS = 300;
const REFRESH_SECONDS = 30 * 24 * 3600;
const CLOCK_SKEW = 60;

export interface OAuthConfig {
	issuer: string; // https://lrd-mcp.example.com (never change it)
	resource: string; // https://lrd-mcp.example.com/mcp
	trustedIssuers: string[]; // exact ID-JAG issuer URLs
	allowedDomains: string[]; // email domains whose users may sign in
	tokenSecret: string;
	accessTokenSeconds: number;
}

export interface OAuthStore {
	putCode(hash: string, rec: CodeRecord): Promise<void>;
	takeCode(hash: string): Promise<CodeRecord | null>; // reads and deletes
	putRefresh(hash: string, rec: GrantRecord): Promise<void>;
	takeRefresh(hash: string): Promise<GrantRecord | null>; // reads and deletes
	useJti(iss: string, jti: string, expiresAt: number): Promise<boolean>; // false: seen before
}

export interface GrantRecord {
	client_id: string;
	email: string;
	resource: string;
	scope: string | null;
	expires_at: number;
}

export interface CodeRecord extends GrantRecord {
	redirect_uri: string;
	code_challenge: string;
}

// Every fetch here asks for redirect: "manual", so a redirect comes back as a
// 3xx, which is not ok, and is refused. (Workers has no "error" mode: it throws.)
export type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export class OAuthError extends Error {
	constructor(
		public code: string,
		public description: string,
		public status = 400,
	) {
		super(description);
	}
}

// ── metadata ───────────────────────────────────────────────────────────────

export function authServerMetadata(cfg: OAuthConfig) {
	return {
		issuer: cfg.issuer,
		authorization_endpoint: `${cfg.issuer}/authorize`,
		token_endpoint: `${cfg.issuer}/token`,
		response_types_supported: ["code"],
		grant_types_supported: ["authorization_code", "refresh_token", JWT_BEARER],
		code_challenge_methods_supported: ["S256"],
		token_endpoint_auth_methods_supported: ["none"],
		client_id_metadata_document_supported: true,
		scopes_supported: [SCOPE, "offline_access"],
		authorization_response_iss_parameter_supported: true,
	};
}

export function protectedResourceMetadata(cfg: OAuthConfig) {
	return {
		resource: cfg.resource,
		authorization_servers: [cfg.issuer],
		scopes_supported: [SCOPE],
		bearer_methods_supported: ["header"],
		resource_name: "LED Raster Designer",
	};
}

// ── small helpers ──────────────────────────────────────────────────────────

const enc = new TextEncoder();

export function b64url(bytes: ArrayBuffer | Uint8Array): string {
	const b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
	let s = "";
	for (const c of b) s += String.fromCharCode(c);
	return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export async function sha256(text: string): Promise<string> {
	return b64url(await crypto.subtle.digest("SHA-256", enc.encode(text)));
}

export function randomToken(): string {
	return b64url(crypto.getRandomValues(new Uint8Array(32)));
}

function now(): number {
	return Math.floor(Date.now() / 1000);
}

// The same resource, ignoring a trailing slash, host letter case and a
// default port.
export function sameResource(a: string, b: string): boolean {
	const norm = (u: string) => {
		try {
			const x = new URL(u);
			const port = x.port && !((x.protocol === "https:" && x.port === "443") || (x.protocol === "http:" && x.port === "80")) ? `:${x.port}` : "";
			return `${x.protocol}//${x.hostname.toLowerCase()}${port}${x.pathname.replace(/\/+$/, "")}${x.search}`;
		} catch {
			return null;
		}
	};
	const na = norm(a);
	return na !== null && na === norm(b);
}

export function emailAllowed(email: unknown, cfg: OAuthConfig): email is string {
	if (typeof email !== "string") return false;
	const at = email.lastIndexOf("@");
	if (at < 1) return false;
	const domain = email.slice(at + 1).toLowerCase();
	return cfg.allowedDomains.some((d) => d.toLowerCase() === domain);
}

// ── clients (CIMD) ─────────────────────────────────────────────────────────

export interface ClientInfo {
	client_id: string;
	client_name?: string;
	redirect_uris: string[];
}

const CLIENT_CACHE_MAX = 64;
const CLIENT_CACHE_TTL_MS = 3600_000;
const OUTBOUND_TIMEOUT_MS = 5000;
const clientCache = new Map<string, { at: number; info: ClientInfo }>();

function isDisallowedClientHost(hostname: string): boolean {
	const h = hostname.toLowerCase();
	if (!h || h === "localhost" || h.startsWith("[") || /^\d+\.\d+\.\d+\.\d+$/.test(h)) return true;
	return h.endsWith(".local") || h.endsWith(".lan") || h.endsWith(".internal") || h.endsWith(".home.arpa");
}

function cacheClientInfo(clientId: string, info: ClientInfo) {
	const t = Date.now();
	if (clientCache.size >= CLIENT_CACHE_MAX) {
		for (const [k, v] of clientCache) {
			if (t - v.at >= CLIENT_CACHE_TTL_MS) clientCache.delete(k);
		}
		if (clientCache.size >= CLIENT_CACHE_MAX) {
			const oldest = clientCache.keys().next().value;
			if (oldest !== undefined) clientCache.delete(oldest);
		}
	}
	clientCache.set(clientId, { at: t, info });
}

export async function clientMetadata(clientId: string, fetcher: Fetch): Promise<ClientInfo> {
	let url: URL;
	try {
		url = new URL(clientId);
	} catch {
		throw new OAuthError("invalid_client", "client_id must be the URL of a client metadata document");
	}
	if (url.protocol !== "https:" || url.port || url.username || url.password || url.hash || url.pathname === "/" || isDisallowedClientHost(url.hostname)) {
		throw new OAuthError("invalid_client", "client_id must be a public https URL with a path");
	}
	const hit = clientCache.get(clientId);
	if (hit && Date.now() - hit.at < CLIENT_CACHE_TTL_MS) return hit.info;
	let doc: any;
	try {
		const resp = await fetcher(clientId, {
			headers: { Accept: "application/json" },
			redirect: "manual",
			signal: AbortSignal.timeout(OUTBOUND_TIMEOUT_MS),
		});
		if (!resp.ok) throw new Error(`status ${resp.status}`);
		doc = await readResponseJson(resp, MAX_METADATA_BYTES);
	} catch (e) {
		throw new OAuthError("invalid_client", `could not read the client metadata document (${(e as Error).message})`);
	}
	if (!doc || doc.client_id !== clientId || !Array.isArray(doc.redirect_uris)) {
		throw new OAuthError("invalid_client", "the client metadata document does not name this client_id");
	}
	const info: ClientInfo = { client_id: clientId, client_name: doc.client_name, redirect_uris: doc.redirect_uris.filter((u: unknown) => typeof u === "string") };
	cacheClientInfo(clientId, info);
	return info;
}

// A registered redirect URI, matched exactly - except a loopback one
// (Claude Code), which matches on any port.
export function redirectAllowed(redirectUri: string, registered: string[]): boolean {
	if (registered.includes(redirectUri)) return true;
	let r: URL;
	try {
		r = new URL(redirectUri);
	} catch {
		return false;
	}
	if (r.protocol !== "http:" || !["localhost", "127.0.0.1", "[::1]"].includes(r.hostname)) return false;
	return registered.some((u) => {
		try {
			const g = new URL(u);
			return g.protocol === "http:" && g.hostname === r.hostname && g.pathname === r.pathname && g.search === r.search;
		} catch {
			return false;
		}
	});
}

// ── /authorize ─────────────────────────────────────────────────────────────

export interface AuthorizeRequest {
	client_id: string;
	client_name?: string;
	redirect_uri: string;
	state?: string;
	code_challenge: string;
	resource: string;
	scope: string | null;
}

// Checks an authorization request. Errors that cannot be sent back to the
// client (bad client or redirect URI) throw; the rest are for the redirect.
export async function checkAuthorize(params: URLSearchParams, cfg: OAuthConfig, fetcher: Fetch): Promise<AuthorizeRequest> {
	const clientId = params.get("client_id") || "";
	const redirectUri = params.get("redirect_uri") || "";
	const client = await clientMetadata(clientId, fetcher);
	if (!redirectAllowed(redirectUri, client.redirect_uris)) {
		throw new OAuthError("invalid_request", "redirect_uri is not registered for this client");
	}
	const back = (code: string, description: string) => {
		const e = new OAuthError(code, description);
		(e as any).redirect = redirectUri;
		(e as any).state = params.get("state");
		return e;
	};
	if (params.get("response_type") !== "code") throw back("unsupported_response_type", "response_type must be code");
	const challenge = params.get("code_challenge") || "";
	if (!challenge || params.get("code_challenge_method") !== "S256") throw back("invalid_request", "PKCE with S256 is required");
	const resource = params.get("resource") || cfg.resource;
	if (!sameResource(resource, cfg.resource)) throw back("invalid_target", "resource is not this server");
	return {
		client_id: clientId,
		client_name: client.client_name,
		redirect_uri: redirectUri,
		state: params.get("state") || undefined,
		code_challenge: challenge,
		resource: cfg.resource,
		scope: params.get("scope"),
	};
}

// The consent form carries the checked request, signed, so the POST that
// approves it cannot be changed or made up.
export async function sealRequest(req: AuthorizeRequest, email: string, cfg: OAuthConfig): Promise<string> {
	return new SignJWT({ req, email, typ: "lrd-consent" })
		.setProtectedHeader({ alg: "HS256" })
		.setIssuedAt()
		.setExpirationTime("10m")
		.sign(enc.encode(cfg.tokenSecret));
}

export async function openRequest(sealed: string, email: string, cfg: OAuthConfig): Promise<AuthorizeRequest> {
	try {
		const { payload } = await jwtVerify(sealed, enc.encode(cfg.tokenSecret), { algorithms: ["HS256"] });
		if (payload.typ !== "lrd-consent" || payload.email !== email) throw new Error("not this user's request");
		return payload.req as AuthorizeRequest;
	} catch {
		throw new OAuthError("invalid_request", "The sign-in request expired or was changed. Start again from Claude.");
	}
}

export async function issueCode(req: AuthorizeRequest, email: string, cfg: OAuthConfig, store: OAuthStore): Promise<string> {
	const code = randomToken();
	await store.putCode(await sha256(code), {
		client_id: req.client_id,
		redirect_uri: req.redirect_uri,
		code_challenge: req.code_challenge,
		email,
		resource: req.resource,
		scope: req.scope,
		expires_at: now() + CODE_SECONDS,
	});
	const back = new URL(req.redirect_uri);
	back.searchParams.set("code", code);
	if (req.state) back.searchParams.set("state", req.state);
	back.searchParams.set("iss", cfg.issuer);
	return back.toString();
}

// ── access tokens ──────────────────────────────────────────────────────────

export async function mintAccessToken(email: string, clientId: string, cfg: OAuthConfig, via: string) {
	const token = await new SignJWT({ email, client_id: clientId, scope: SCOPE, via })
		.setProtectedHeader({ alg: "HS256", typ: "at+jwt" })
		.setIssuer(cfg.issuer)
		.setAudience(cfg.resource)
		.setSubject(email)
		.setIssuedAt()
		.setExpirationTime(now() + cfg.accessTokenSeconds)
		.setJti(randomToken())
		.sign(enc.encode(cfg.tokenSecret));
	return { access_token: token, token_type: "Bearer", expires_in: cfg.accessTokenSeconds, scope: SCOPE };
}

// The signed-in email for a bearer token, or null.
export async function verifyAccessToken(token: string, cfg: OAuthConfig): Promise<string | null> {
	try {
		const { payload, protectedHeader } = await jwtVerify(token, enc.encode(cfg.tokenSecret), {
			algorithms: ["HS256"],
			issuer: cfg.issuer,
			audience: cfg.resource,
		});
		if (protectedHeader.typ !== "at+jwt" || !emailAllowed(payload.email, cfg)) return null;
		return payload.email as string;
	} catch {
		return null;
	}
}

// ── /token ─────────────────────────────────────────────────────────────────

export async function token(form: URLSearchParams, cfg: OAuthConfig, store: OAuthStore, fetcher: Fetch) {
	const grant = form.get("grant_type");
	if (grant === "authorization_code") return codeGrant(form, cfg, store);
	if (grant === "refresh_token") return refreshGrant(form, cfg, store);
	if (grant === JWT_BEARER) return jwtBearerGrant(form, cfg, store, fetcher);
	throw new OAuthError("unsupported_grant_type", "grant_type is not supported");
}

async function newRefresh(rec: Omit<GrantRecord, "expires_at">, store: OAuthStore): Promise<string> {
	const refresh = randomToken();
	await store.putRefresh(await sha256(refresh), { ...rec, expires_at: now() + REFRESH_SECONDS });
	return refresh;
}

async function codeGrant(form: URLSearchParams, cfg: OAuthConfig, store: OAuthStore) {
	const code = form.get("code") || "";
	const rec = code ? await store.takeCode(await sha256(code)) : null;
	if (!rec || rec.expires_at < now()) throw new OAuthError("invalid_grant", "the code is not valid or has expired");
	if (form.get("client_id") !== rec.client_id) throw new OAuthError("invalid_grant", "the code was issued to another client");
	if (form.get("redirect_uri") !== rec.redirect_uri) throw new OAuthError("invalid_grant", "redirect_uri does not match");
	const verifier = form.get("code_verifier") || "";
	if (!verifier || (await sha256(verifier)) !== rec.code_challenge) throw new OAuthError("invalid_grant", "PKCE check failed");
	const resource = form.get("resource");
	if (resource && !sameResource(resource, rec.resource)) throw new OAuthError("invalid_target", "resource is not this server");
	const access = await mintAccessToken(rec.email, rec.client_id, cfg, "code");
	const refresh_token = await newRefresh({ client_id: rec.client_id, email: rec.email, resource: rec.resource, scope: rec.scope }, store);
	return { ...access, refresh_token };
}

async function refreshGrant(form: URLSearchParams, cfg: OAuthConfig, store: OAuthStore) {
	const refresh = form.get("refresh_token") || "";
	const rec = refresh ? await store.takeRefresh(await sha256(refresh)) : null;
	if (!rec || rec.expires_at < now()) throw new OAuthError("invalid_grant", "the refresh token is not valid or has expired");
	if (form.get("client_id") !== rec.client_id) throw new OAuthError("invalid_grant", "the refresh token was issued to another client");
	if (!emailAllowed(rec.email, cfg)) throw new OAuthError("invalid_grant", "this user may no longer sign in");
	const access = await mintAccessToken(rec.email, rec.client_id, cfg, "refresh");
	// Rotated: the old one is gone (takeRefresh), the new one goes back.
	const refresh_token = await newRefresh({ client_id: rec.client_id, email: rec.email, resource: rec.resource, scope: rec.scope }, store);
	return { ...access, refresh_token };
}

// ── auto-connect: the jwt-bearer grant with an ID-JAG ──────────────────────

const jwksCache = new Map<string, { at: number; set: ReturnType<typeof createLocalJWKSet> }>();

async function issuerKeys(iss: string, fetcher: Fetch, fresh: boolean) {
	const hit = jwksCache.get(iss);
	if (hit && !fresh && Date.now() - hit.at < 3600_000) return hit.set;
	const get = async (url: string) => {
		const resp = await fetcher(url, {
			headers: { Accept: "application/json" },
			redirect: "manual",
			signal: AbortSignal.timeout(OUTBOUND_TIMEOUT_MS),
		});
		if (!resp.ok) throw new Error(`${url} answered ${resp.status}`);
		return readResponseJson<any>(resp, 64 * 1024);
	};
	const discovery = await get(`${iss.replace(/\/+$/, "")}/.well-known/openid-configuration`);
	if (discovery.issuer !== iss || typeof discovery.jwks_uri !== "string" || !discovery.jwks_uri.startsWith("https://")) {
		throw new Error("the issuer's discovery document does not match it");
	}
	const set = createLocalJWKSet((await get(discovery.jwks_uri)) as JSONWebKeySet);
	jwksCache.set(iss, { at: Date.now(), set });
	return set;
}

async function jwtBearerGrant(form: URLSearchParams, cfg: OAuthConfig, store: OAuthStore, fetcher: Fetch) {
	const assertion = form.get("assertion") || "";
	const clientId = form.get("client_id") || "";
	const bad = (why: string) => new OAuthError("invalid_grant", why);

	// 1. Issuer: an exact match for a trusted issuer, before any key is fetched.
	let unverified: JWTPayload;
	try {
		const part = assertion.split(".")[1];
		unverified = JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(part.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0))));
	} catch {
		throw bad("the assertion is not a JWT");
	}
	const iss = unverified.iss;
	if (typeof iss !== "string" || !cfg.trustedIssuers.includes(iss)) throw bad("the assertion's issuer is not trusted by this server");

	// 4. Type, from the header.
	let header;
	try {
		header = decodeProtectedHeader(assertion);
	} catch {
		throw bad("the assertion's header cannot be read");
	}
	if (header.typ !== "oauth-id-jag+jwt") throw bad("the assertion's typ must be oauth-id-jag+jwt");

	// 2, 3, 5, 8. Keys from the issuer's discovery document, signature (ES256
	// or RS256 only), audience, time.
	let payload: JWTPayload;
	const verify = async (fresh: boolean) =>
		(
			await jwtVerify(assertion, await issuerKeys(iss, fetcher, fresh), {
				algorithms: ["ES256", "RS256"],
				issuer: iss,
				audience: cfg.issuer,
				clockTolerance: CLOCK_SKEW,
				typ: "oauth-id-jag+jwt",
			})
		).payload;
	try {
		try {
			payload = await verify(false);
		} catch (e) {
			if (!(e instanceof joseErrors.JWKSNoMatchingKey)) throw e;
			payload = await verify(true); // a new key: fetch the set again
		}
	} catch (e) {
		if (e instanceof OAuthError) throw e;
		throw bad(`the assertion did not verify (${(e as Error).message})`);
	}
	const aud = payload.aud;
	if (Array.isArray(aud) ? aud.length !== 1 || aud[0] !== cfg.issuer : aud !== cfg.issuer) throw bad("the assertion's audience is not this server");
	if (typeof payload.iat !== "number" || payload.iat > now() + CLOCK_SKEW) throw bad("the assertion was issued in the future");
	if (typeof payload.exp !== "number") throw bad("the assertion has no expiry");

	// 6. Client. 7. Subject.
	if (payload.client_id !== clientId) throw bad("the assertion's client_id is not this request's");
	if (typeof payload.sub !== "string" || !payload.sub) throw bad("the assertion has no subject");

	// 10. Resource: the claim, if any, names this server, and so does the
	// request's resource parameter, if any.
	const claim = payload.resource;
	const claimed = claim === undefined ? [] : Array.isArray(claim) ? claim : [claim];
	if (claimed.some((r) => typeof r !== "string" || !sameResource(r, cfg.resource))) {
		throw bad("the assertion is for another server");
	}
	const param = form.get("resource");
	if (param && !sameResource(param, cfg.resource)) throw new OAuthError("invalid_target", "resource is not this server");

	// 9. Replay: each jti once per issuer, remembered past its expiry.
	if (typeof payload.jti !== "string" || !payload.jti) throw bad("the assertion has no jti");
	if (!(await store.useJti(iss, payload.jti, payload.exp + CLOCK_SKEW))) throw bad("the assertion was already used");

	// The user, by email on LEC's verified domain.
	const email = typeof payload.email === "string" ? payload.email.trim().toLowerCase() : "";
	if (!emailAllowed(email, cfg)) {
		throw new OAuthError("access_denied", "Only LEC accounts can use this connector: the Claude account's email must be on an LEC domain.", 400);
	}
	return mintAccessToken(email, clientId, cfg, "id-jag");
}

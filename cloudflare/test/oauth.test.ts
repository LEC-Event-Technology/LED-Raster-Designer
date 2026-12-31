// The sign-in rules (src/oauth.ts): the interactive code flow, refresh
// rotation, and every check claude.com/docs/connectors/building/
// enterprise-managed-auth asks of the jwt-bearer grant.

import { SignJWT, exportJWK, generateKeyPair } from "jose";
import { beforeAll, describe, expect, it } from "vitest";
import {
	JWT_BEARER,
	OAuthError,
	authServerMetadata,
	b64url,
	checkAuthorize,
	issueCode,
	openRequest,
	redirectAllowed,
	sealRequest,
	sha256,
	token,
	verifyAccessToken,
	type CodeRecord,
	type Fetch,
	type GrantRecord,
	type OAuthConfig,
	type OAuthStore,
} from "../src/oauth";
import { workersInit } from "./workers-fetch";

const ISSUER = "https://lrd-mcp.example.com";
const CLAUDE_ISS = "https://identity.anthropic.com/issuers/abc123";
const CLIENT = "https://claude.ai/oauth/mcp-oauth-client-metadata";
const cfg: OAuthConfig = {
	issuer: ISSUER,
	resource: `${ISSUER}/mcp`,
	trustedIssuers: [CLAUDE_ISS],
	allowedDomains: ["example.com"],
	tokenSecret: "x".repeat(40),
	accessTokenSeconds: 3600,
};

class MemoryStore implements OAuthStore {
	codes = new Map<string, CodeRecord>();
	refresh = new Map<string, GrantRecord>();
	jtis = new Set<string>();
	async putCode(h: string, r: CodeRecord) {
		this.codes.set(h, r);
	}
	async takeCode(h: string) {
		const r = this.codes.get(h) ?? null;
		this.codes.delete(h);
		return r;
	}
	async putRefresh(h: string, r: GrantRecord) {
		this.refresh.set(h, r);
	}
	async takeRefresh(h: string) {
		const r = this.refresh.get(h) ?? null;
		this.refresh.delete(h);
		return r;
	}
	async useJti(iss: string, jti: string) {
		const k = `${iss} ${jti}`;
		if (this.jtis.has(k)) return false;
		this.jtis.add(k);
		return true;
	}
}

let keys: Awaited<ReturnType<typeof generateKeyPair>>;
let jwks: any;
const fetched: string[] = [];

const fakeFetch: Fetch = async (url, init) => {
	workersInit(init);
	fetched.push(url);
	if (url === CLIENT) {
		return Response.json({ client_id: CLIENT, client_name: "Claude", redirect_uris: ["https://claude.ai/api/mcp/auth_callback"] });
	}
	if (url === "https://claude.ai/oauth/claude-code-client-metadata") {
		return Response.json({ client_id: url, redirect_uris: ["http://localhost/callback", "http://127.0.0.1/callback"] });
	}
	if (url === `${CLAUDE_ISS}/.well-known/openid-configuration`) {
		return Response.json({ issuer: CLAUDE_ISS, jwks_uri: "https://identity.anthropic.com/jwks/abc123" });
	}
	if (url === "https://identity.anthropic.com/jwks/abc123") return Response.json(jwks);
	return new Response("nope", { status: 404 });
};

beforeAll(async () => {
	keys = await generateKeyPair("ES256");
	jwks = { keys: [{ ...(await exportJWK(keys.publicKey)), kid: "k1", alg: "ES256", use: "sig" }] };
});

function t() {
	return Math.floor(Date.now() / 1000);
}

async function assertion(claims: Record<string, unknown> = {}, header: Record<string, unknown> = {}) {
	const body = {
		iss: CLAUDE_ISS,
		sub: "opaque-sub",
		email: "Tech@EXAMPLE.com",
		aud: [ISSUER],
		client_id: CLIENT,
		resource: `${ISSUER}/mcp`,
		iat: t(),
		exp: t() + 45,
		jti: crypto.randomUUID(),
		...claims,
	};
	return new SignJWT(body as any).setProtectedHeader({ alg: "ES256", kid: "k1", typ: "oauth-id-jag+jwt", ...header }).sign(keys.privateKey);
}

function bearerForm(a: string, extra: Record<string, string> = {}) {
	return new URLSearchParams({ grant_type: JWT_BEARER, assertion: a, client_id: CLIENT, resource: `${ISSUER}/mcp`, ...extra });
}

async function refused(p: Promise<unknown>): Promise<OAuthError> {
	try {
		await p;
	} catch (e) {
		expect(e).toBeInstanceOf(OAuthError);
		return e as OAuthError;
	}
	throw new Error("was not refused");
}

describe("metadata", () => {
	it("advertises what Claude needs for CIMD and auto-connect", () => {
		const m = authServerMetadata(cfg);
		expect(m.issuer).toBe(ISSUER);
		expect(m.client_id_metadata_document_supported).toBe(true);
		expect(m.token_endpoint_auth_methods_supported).toContain("none");
		expect(m.grant_types_supported).toContain(JWT_BEARER);
		expect(m.code_challenge_methods_supported).toEqual(["S256"]);
	});
});

describe("redirect URIs", () => {
	it("match exactly, and loopback ones on any port", () => {
		const reg = ["https://claude.ai/api/mcp/auth_callback", "http://localhost/callback", "http://127.0.0.1/callback"];
		expect(redirectAllowed("https://claude.ai/api/mcp/auth_callback", reg)).toBe(true);
		expect(redirectAllowed("http://localhost:3118/callback", reg)).toBe(true);
		expect(redirectAllowed("http://127.0.0.1:50000/callback", reg)).toBe(true);
		expect(redirectAllowed("https://claude.ai/api/mcp/other", reg)).toBe(false);
		expect(redirectAllowed("http://localhost:3118/evil", reg)).toBe(false);
		expect(redirectAllowed("https://evil.example/callback", reg)).toBe(false);
	});
});

describe("interactive sign-in", () => {
	const verifier = "v".repeat(50);
	async function authorizeParams(extra: Record<string, string> = {}) {
		return new URLSearchParams({
			response_type: "code",
			client_id: CLIENT,
			redirect_uri: "https://claude.ai/api/mcp/auth_callback",
			code_challenge: b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier))),
			code_challenge_method: "S256",
			state: "st",
			resource: `${ISSUER}/mcp`,
			...extra,
		});
	}

	it("issues a code, then tokens, then rotates the refresh token", async () => {
		const store = new MemoryStore();
		const req = await checkAuthorize(await authorizeParams(), cfg, fakeFetch);
		const sealed = await sealRequest(req, "tech@example.com", cfg);
		await expect(openRequest(sealed, "other@example.com", cfg)).rejects.toBeInstanceOf(OAuthError);
		const back = new URL(await issueCode(await openRequest(sealed, "tech@example.com", cfg), "tech@example.com", cfg, store));
		expect(back.origin + back.pathname).toBe("https://claude.ai/api/mcp/auth_callback");
		expect(back.searchParams.get("state")).toBe("st");
		expect(back.searchParams.get("iss")).toBe(ISSUER);
		const code = back.searchParams.get("code")!;

		const form = (v: string) =>
			new URLSearchParams({ grant_type: "authorization_code", code, client_id: CLIENT, redirect_uri: "https://claude.ai/api/mcp/auth_callback", code_verifier: v });
		const tok: any = await token(form(verifier), cfg, store, fakeFetch);
		expect(tok.token_type).toBe("Bearer");
		expect(await verifyAccessToken(tok.access_token, cfg)).toBe("tech@example.com");
		// a code is used once
		expect((await refused(token(form(verifier), cfg, store, fakeFetch))).code).toBe("invalid_grant");

		const r1: any = await token(new URLSearchParams({ grant_type: "refresh_token", refresh_token: tok.refresh_token, client_id: CLIENT }), cfg, store, fakeFetch);
		expect(r1.refresh_token).not.toBe(tok.refresh_token);
		const reuse = await refused(token(new URLSearchParams({ grant_type: "refresh_token", refresh_token: tok.refresh_token, client_id: CLIENT }), cfg, store, fakeFetch));
		expect(reuse.code).toBe("invalid_grant");
	});

	it("refuses a wrong PKCE verifier", async () => {
		const store = new MemoryStore();
		const req = await checkAuthorize(await authorizeParams(), cfg, fakeFetch);
		const code = new URL(await issueCode(req, "tech@example.com", cfg, store)).searchParams.get("code")!;
		const e = await refused(
			token(new URLSearchParams({ grant_type: "authorization_code", code, client_id: CLIENT, redirect_uri: req.redirect_uri, code_verifier: "w".repeat(50) }), cfg, store, fakeFetch),
		);
		expect(e.code).toBe("invalid_grant");
	});

	it("refuses an unregistered redirect, plain PKCE, another resource", async () => {
		expect((await refused(checkAuthorize(await authorizeParams({ redirect_uri: "https://evil.example/cb" }), cfg, fakeFetch))).code).toBe("invalid_request");
		expect((await refused(checkAuthorize(await authorizeParams({ code_challenge_method: "plain" }), cfg, fakeFetch))).code).toBe("invalid_request");
		expect((await refused(checkAuthorize(await authorizeParams({ resource: "https://other.example/mcp" }), cfg, fakeFetch))).code).toBe("invalid_target");
	});

	it("takes Claude Code's loopback redirect", async () => {
		const req = await checkAuthorize(
			await authorizeParams({ client_id: "https://claude.ai/oauth/claude-code-client-metadata", redirect_uri: "http://localhost:4567/callback" }),
			cfg,
			fakeFetch,
		);
		expect(req.redirect_uri).toBe("http://localhost:4567/callback");
	});
});

describe("auto-connect (jwt-bearer with an ID-JAG)", () => {
	it("signs an LEC user in, with no refresh token", async () => {
		const tok: any = await token(bearerForm(await assertion()), cfg, new MemoryStore(), fakeFetch);
		expect(tok.refresh_token).toBeUndefined();
		expect(tok.expires_in).toBe(3600);
		expect(await verifyAccessToken(tok.access_token, cfg)).toBe("tech@example.com");
	});

	it("works without a resource claim or parameter, and with a trailing slash", async () => {
		const form = bearerForm(await assertion({ resource: undefined }));
		form.delete("resource");
		await token(form, cfg, new MemoryStore(), fakeFetch);
		await token(bearerForm(await assertion({ resource: `${ISSUER}/mcp/` })), cfg, new MemoryStore(), fakeFetch);
	});

	it("refuses an assertion used twice", async () => {
		const store = new MemoryStore();
		const a = await assertion();
		await token(bearerForm(a), cfg, store, fakeFetch);
		expect((await refused(token(bearerForm(a), cfg, store, fakeFetch))).code).toBe("invalid_grant");
	});

	it("refuses an issuer it does not trust, even one that differs only in its path, before fetching keys", async () => {
		fetched.length = 0;
		const e = await refused(token(bearerForm(await assertion({ iss: `${CLAUDE_ISS}x` })), cfg, new MemoryStore(), fakeFetch));
		expect(e.code).toBe("invalid_grant");
		expect(fetched).toEqual([]);
	});

	it("refuses the wrong audience, client, type, algorithm, or no subject", async () => {
		const s = () => new MemoryStore();
		expect((await refused(token(bearerForm(await assertion({ aud: ["https://other.example"] })), cfg, s(), fakeFetch))).code).toBe("invalid_grant");
		expect((await refused(token(bearerForm(await assertion({ aud: [ISSUER, "https://other.example"] })), cfg, s(), fakeFetch))).code).toBe("invalid_grant");
		expect((await refused(token(bearerForm(await assertion({ client_id: "https://evil.example/c" })), cfg, s(), fakeFetch))).code).toBe("invalid_grant");
		expect((await refused(token(bearerForm(await assertion({}, { typ: "JWT" })), cfg, s(), fakeFetch))).code).toBe("invalid_grant");
		expect((await refused(token(bearerForm(await assertion({ sub: undefined })), cfg, s(), fakeFetch))).code).toBe("invalid_grant");
		const hs = await new SignJWT({ iss: CLAUDE_ISS, sub: "s", aud: ISSUER, client_id: CLIENT, jti: "j", iat: t(), exp: t() + 30 })
			.setProtectedHeader({ alg: "HS256", typ: "oauth-id-jag+jwt" })
			.sign(new TextEncoder().encode("k".repeat(32)));
		expect((await refused(token(bearerForm(hs), cfg, s(), fakeFetch))).code).toBe("invalid_grant");
	});

	it("refuses an expired assertion and one issued in the future", async () => {
		expect((await refused(token(bearerForm(await assertion({ exp: t() - 120, iat: t() - 200 })), cfg, new MemoryStore(), fakeFetch))).code).toBe("invalid_grant");
		expect((await refused(token(bearerForm(await assertion({ iat: t() + 300, exp: t() + 400 })), cfg, new MemoryStore(), fakeFetch))).code).toBe("invalid_grant");
	});

	it("refuses another server's resource, in the claim or the parameter", async () => {
		expect((await refused(token(bearerForm(await assertion({ resource: "https://other.example/mcp" })), cfg, new MemoryStore(), fakeFetch))).code).toBe("invalid_grant");
		expect(
			(await refused(token(bearerForm(await assertion(), { resource: "https://other.example/mcp" }), cfg, new MemoryStore(), fakeFetch))).code,
		).toBe("invalid_target");
	});

	it("refuses a Claude account whose email is not on an LEC domain", async () => {
		const e = await refused(token(bearerForm(await assertion({ email: "someone@gmail.com" })), cfg, new MemoryStore(), fakeFetch));
		expect(e.code).toBe("access_denied");
		expect((await refused(token(bearerForm(await assertion({ email: "tech@example.com.evil.example" })), cfg, new MemoryStore(), fakeFetch))).code).toBe("access_denied");
	});

	it("refuses a signature from a key the issuer did not publish", async () => {
		const other = await generateKeyPair("ES256");
		const a = await new SignJWT({ iss: CLAUDE_ISS, sub: "s", email: "tech@example.com", aud: [ISSUER], client_id: CLIENT, jti: "x1", iat: t(), exp: t() + 30 })
			.setProtectedHeader({ alg: "ES256", kid: "k1", typ: "oauth-id-jag+jwt" })
			.sign(other.privateKey);
		expect((await refused(token(bearerForm(a), cfg, new MemoryStore(), fakeFetch))).code).toBe("invalid_grant");
	});
});

describe("access tokens", () => {
	it("are refused when changed, for another resource, or signed with another secret", async () => {
		const tok: any = await token(bearerForm(await assertion()), cfg, new MemoryStore(), fakeFetch);
		expect(await verifyAccessToken(tok.access_token + "x", cfg)).toBeNull();
		expect(await verifyAccessToken(tok.access_token, { ...cfg, resource: "https://other.example/mcp" })).toBeNull();
		expect(await verifyAccessToken(tok.access_token, { ...cfg, tokenSecret: "y".repeat(40) })).toBeNull();
		expect(await sha256("abc")).toBe("ungWv48Bz-pBQUDeXa4iI7ADYaOWF3qctBD_YfIAFa0");
	});
});

import { SignJWT, exportJWK, generateKeyPair } from "jose";
import { beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("cloudflare:workers", () => ({
	DurableObject: class {},
	WorkerEntrypoint: class {},
}));

import { BodyTooLargeError, readStreamText, signFileLink, signedFileUrl, verifyFileLink } from "../src/files";
import worker from "../src/index";
import { OAuthError, clientMetadata, type Fetch } from "../src/oauth";
import { type Env, storeSqlAllowed } from "../src/server";
import { D1OAuthStore } from "../src/store";

const FILE_KEY = "f".repeat(40);
const TOKEN_SECRET = "t".repeat(40);
const MCP_ORIGIN = "https://lrd-mcp.example.com";
const EDITOR_ORIGIN = "https://lrd.example.com";

describe("StoreGateway SQL allowlist", () => {
	it("allows every parameterized show_store query shape", () => {
		const valid = [
			"SELECT doc FROM shows WHERE id = ?",
			"INSERT INTO shows (id, name, doc, rev, updated_by, updated_at) VALUES (?, ?, ?, 1, ?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name, doc = excluded.doc, rev = shows.rev + 1, updated_by = COALESCE(excluded.updated_by, shows.updated_by), updated_at = excluded.updated_at",
			"INSERT INTO show_versions (show_id, version, doc, saved_by, saved_at, note) SELECT ?, COALESCE(MAX(version), 0) + 1, ?, ?, ?, ? FROM show_versions WHERE show_id = ? RETURNING version",
			"SELECT version, saved_by, saved_at, note FROM show_versions WHERE show_id = ? ORDER BY version DESC",
			"SELECT doc FROM show_versions WHERE show_id = ? AND version = ?",
			"SELECT id, name, external_ref, rev, updated_by, updated_at, archived FROM shows WHERE archived = 0 ORDER BY updated_at DESC",
			"SELECT id FROM shows WHERE external_ref = ?",
			"UPDATE shows SET external_ref = ? WHERE id = ?",
			"INSERT INTO jobs (id, show_id, kinds, state, requested_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
			"UPDATE jobs SET state = ?, finished_at = ? WHERE id = ?",
			"SELECT * FROM jobs WHERE id = ?",
			"SELECT * FROM jobs WHERE show_id = ? ORDER BY created_at DESC LIMIT ?",
			"INSERT INTO outputs (id, show_id, job_id, kind, filename, mime, size, blob_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
			"SELECT * FROM outputs WHERE id = ?",
			"SELECT * FROM outputs WHERE show_id = ? AND job_id = ? ORDER BY created_at DESC, filename",
		];
		for (const sql of valid) {
			expect(storeSqlAllowed(sql), sql).toBe(true);
		}
	});

	it("refuses OAuth tables, SQLite metadata, DDL, deletes, comments, and multi-statements", () => {
		const blocked = [
			"SELECT * FROM oauth_codes",
			"SELECT * FROM oauth_refresh",
			"SELECT * FROM oauth_jti",
			"SELECT sql FROM sqlite_master",
			"SELECT * FROM shows JOIN sqlite_schema ON 1=1",
			"PRAGMA table_info(shows)",
			"DROP TABLE shows",
			"DELETE FROM shows",
			"DELETE FROM shows WHERE id = ?",
			"ALTER TABLE shows ADD COLUMN x TEXT",
			"UPDATE shows SET doc = '{}'",
			"SELECT doc FROM shows WHERE id = ?; DROP TABLE shows",
			"SELECT doc FROM shows -- comment",
			"SELECT /* x */ doc FROM shows WHERE id = ?",
			"SELECT r.email FROM shows, oauth_refresh r",
			'SELECT (SELECT email FROM "oauth_refresh") FROM shows',
			"SELECT (SELECT sql FROM [sqlite_master]) FROM shows",
			"SELECT name FROM shows, pragma_table_info('shows')",
			"INSERT INTO shows (id, doc, updated_at) SELECT email, token_hash, 1 FROM jobs, oauth_refresh",
			"UPDATE jobs SET error = (SELECT email FROM `oauth_codes`) WHERE id = ?",
		];
		for (const sql of blocked) {
			expect(storeSqlAllowed(sql), sql).toBe(false);
		}
	});
});

describe("signed /files/<id> verification and edge R2 streaming", () => {
	it("verifies valid HMAC-SHA256 signatures and rejects expired or tampered links", async () => {
		const url = await signedFileUrl(MCP_ORIGIN, "out123", FILE_KEY, 60, 1000);
		expect(url).toMatch(/^https:\/\/lrd-mcp\.example\.com\/files\/out123\?exp=1060&sig=[0-9a-f]{64}$/);
		const parsed = new URL(url!);
		const sig = parsed.searchParams.get("sig");
		expect(await verifyFileLink("out123", "1060", sig, FILE_KEY, 1059)).toBe(true);
		expect(await verifyFileLink("out123", "1060", sig, FILE_KEY, 1061)).toBe(false);
		expect(await verifyFileLink("out124", "1060", sig, FILE_KEY, 1020)).toBe(false);
		expect(await verifyFileLink("out123", "1060", `${sig!.slice(0, -2)}00`, FILE_KEY, 1020)).toBe(false);
		expect(await signFileLink("out123", 1060, "too-short")).toBeNull();
	});

	it("streams signed files straight from D1 + R2 with security headers without waking the container", async () => {
		let containerCalled = false;
		const env: Env = {
			LRD_SERVER: {
				getByName: () => ({
					fetch: async () => {
						containerCalled = true;
						return new Response("container");
					},
				}),
			} as any,
			DB: {
				prepare: () => ({
					bind: (id: string) => ({
						first: async () =>
							id === "out1" ? { filename: ' Binder "Final".pdf ', mime: "application/pdf", blob_key: "s1/j1/binder.pdf" } : null,
					}),
				}),
			} as any,
			FILES: {
				get: async (key: string) => (key === "s1/j1/binder.pdf" ? { body: "PDF-BYTES", httpMetadata: { contentType: "application/pdf" } } : null),
			} as any,
			MCP_ORIGIN,
			EDITOR_ORIGIN,
			ALLOWED_EMAIL_DOMAINS: "example.com",
			TRUSTED_ISSUERS: "",
			ACCESS_TEAM_DOMAIN: "https://team.cloudflareaccess.com",
			ACCESS_AUD_MCP: "aud-mcp",
			ACCESS_AUD_EDITOR: "aud-ed",
			TOKEN_SECRET,
			FILE_KEY,
		};

		const goodUrl = (await signedFileUrl(MCP_ORIGIN, "out1", FILE_KEY))!;
		const resp = await worker.fetch(new Request(goodUrl), env);
		expect(resp.status).toBe(200);
		expect(await resp.text()).toBe("PDF-BYTES");
		expect(containerCalled).toBe(false);
		expect(resp.headers.get("X-Content-Type-Options")).toBe("nosniff");
		expect(resp.headers.get("Cache-Control")).toBe("private, no-store");
		expect(resp.headers.get("Referrer-Policy")).toBe("no-referrer");
		expect(resp.headers.get("Content-Disposition")).toBe('attachment; filename="Binder _Final_.pdf"');

		const badResp = await worker.fetch(new Request(`${goodUrl}0`), env);
		expect(badResp.status).toBe(403);
	});
});

describe("bounded request bodies, CIMD clientMetadata guards, D1 pruning, and POST /authorize Origin", () => {
	let accessKeys: Awaited<ReturnType<typeof generateKeyPair>>;
	let accessJwks: unknown;

	beforeAll(async () => {
		accessKeys = await generateKeyPair("RS256");
		accessJwks = { keys: [{ ...(await exportJWK(accessKeys.publicKey)), kid: "a1", alg: "RS256", use: "sig" }] };
	});

	it("aborts streams exceeding maxBytes even without Content-Length", async () => {
		const stream = new ReadableStream<Uint8Array>({
			start(controller) {
				controller.enqueue(new Uint8Array(20_000));
				controller.enqueue(new Uint8Array(20_000));
				controller.close();
			},
		});
		await expect(readStreamText(stream, null, 32_768)).rejects.toBeInstanceOf(BodyTooLargeError);
	});

	it("returns 413 on oversized POST /token bodies", async () => {
		const env = {
			MCP_ORIGIN,
			EDITOR_ORIGIN,
			ALLOWED_EMAIL_DOMAINS: "example.com",
			TRUSTED_ISSUERS: "",
			ACCESS_TEAM_DOMAIN: "https://team.cloudflareaccess.com",
			ACCESS_AUD_MCP: "aud",
			ACCESS_AUD_EDITOR: "aud2",
			TOKEN_SECRET,
			FILE_KEY,
		} as Env;
		const big = "a=".concat("x".repeat(40_000));
		const resp = await worker.fetch(new Request(`${MCP_ORIGIN}/token`, { method: "POST", body: big }), env);
		expect(resp.status).toBe(413);
	});

	it("rejects non-443 ports, loopback/IP hosts, and oversized CIMD documents", async () => {
		const noopFetch: Fetch = async () => Response.json({});
		for (const bad of [
			"https://claude.ai:8443/oauth/meta",
			"https://127.0.0.1/oauth/meta",
			"https://10.0.0.1/oauth/meta",
			"https://localhost/oauth/meta",
			"https://box.local/oauth/meta",
			"https://user:pass@claude.ai/oauth/meta",
		]) {
			await expect(clientMetadata(bad, noopFetch), bad).rejects.toBeInstanceOf(OAuthError);
		}
		const hugeFetch: Fetch = async (url) =>
			new Response(JSON.stringify({ client_id: url, pad: "x".repeat(50_000), redirect_uris: [] }), { status: 200 });
		await expect(clientMetadata("https://claude.ai/oauth/huge", hugeFetch)).rejects.toBeInstanceOf(OAuthError);
	});

	it("prunes expired oauth_codes and oauth_refresh rows on insert", async () => {
		const sqls: string[] = [];
		const fakeDb = {
			prepare: (sql: string) => ({
				bind: (..._args: unknown[]) => ({ sql }),
			}),
			batch: async (stmts: { sql: string }[]) => {
				for (const s of stmts) sqls.push(s.sql);
				return [];
			},
		} as any;
		const store = new D1OAuthStore(fakeDb);
		await store.putCode("h1", {
			client_id: "c",
			redirect_uri: "https://claude.ai/cb",
			code_challenge: "ch",
			email: "t@example.com",
			resource: `${MCP_ORIGIN}/mcp`,
			scope: "lrd",
			expires_at: 9999,
		});
		await store.putRefresh("r1", {
			client_id: "c",
			email: "t@example.com",
			resource: `${MCP_ORIGIN}/mcp`,
			scope: "lrd",
			expires_at: 9999,
		});
		expect(sqls[0]).toContain("DELETE FROM oauth_codes WHERE expires_at < ?");
		expect(sqls[2]).toContain("DELETE FROM oauth_refresh WHERE expires_at < ?");
	});

	it(" enforces same-origin on POST /authorize when Access token is valid", async () => {
		const origFetch = globalThis.fetch;
		const team = "https://sec-team.cloudflareaccess.com";
		const aud = "aud-sec";
		globalThis.fetch = (async (input: RequestInfo | URL) => {
			if (String(input) === `${team}/cdn-cgi/access/certs`) return Response.json(accessJwks);
			return new Response("not found", { status: 404 });
		}) as any;
		try {
			const now = Math.floor(Date.now() / 1000);
			const jwt = await new SignJWT({ iss: team, aud: [aud], email: "tech@example.com", iat: now, exp: now + 60 })
				.setProtectedHeader({ alg: "RS256", kid: "a1" })
				.sign(accessKeys.privateKey);
			const env = {
				MCP_ORIGIN,
				EDITOR_ORIGIN,
				ALLOWED_EMAIL_DOMAINS: "example.com, ",
				TRUSTED_ISSUERS: "",
				ACCESS_TEAM_DOMAIN: team,
				ACCESS_AUD_MCP: aud,
				ACCESS_AUD_EDITOR: aud,
				TOKEN_SECRET,
				FILE_KEY,
			} as Env;
			const crossOrigin = await worker.fetch(
				new Request(`${MCP_ORIGIN}/authorize`, {
					method: "POST",
					headers: {
						"Cf-Access-Jwt-Assertion": jwt,
						Origin: "https://evil.example",
						"Content-Type": "application/x-www-form-urlencoded",
					},
					body: "decision=allow&request=abc",
				}),
				env,
			);
			expect(crossOrigin.status).toBe(403);
		} finally {
			globalThis.fetch = origFetch;
		}
	});
});

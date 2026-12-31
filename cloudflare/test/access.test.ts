// The Cloudflare Access check (src/access.ts): a signed-in email comes only
// from a token this team signed for this application.

import { SignJWT, exportJWK, generateKeyPair } from "jose";
import { beforeAll, describe, expect, it } from "vitest";
import { accessEmail } from "../src/access";
import type { Fetch } from "../src/oauth";
import { workersInit } from "./workers-fetch";

const AUD = "a".repeat(64);
let keys: Awaited<ReturnType<typeof generateKeyPair>>;
let other: typeof keys;
let jwks: unknown;
let n = 0;

beforeAll(async () => {
	keys = await generateKeyPair("RS256");
	other = await generateKeyPair("RS256");
	jwks = { keys: [{ ...(await exportJWK(keys.publicKey)), kid: "k1", alg: "RS256", use: "sig" }] };
});

const certs: Fetch = async (url, init) => {
	workersInit(init);
	return url.endsWith("/cdn-cgi/access/certs") ? Response.json(jwks) : new Response("nope", { status: 404 });
};

// A team of its own for each test: the keys are cached by team.
const newTeam = () => `https://team${++n}.cloudflareaccess.com`;

async function ask(team: string, claims: Record<string, unknown> = {}, key = keys.privateKey, fetcher = certs, aud = AUD) {
	const now = Math.floor(Date.now() / 1000);
	const jwt = await new SignJWT({ iss: team, aud: [AUD], email: "Tech@EXAMPLE.com", iat: now, exp: now + 60, ...claims })
		.setProtectedHeader({ alg: "RS256", kid: "k1" })
		.sign(key);
	return accessEmail(new Request("https://lrd.example.com/", { headers: { "Cf-Access-Jwt-Assertion": jwt } }), team, aud, fetcher);
}

describe("Cloudflare Access", () => {
	it("reads the email from a token of this team and application", async () => {
		expect(await ask(newTeam())).toBe("tech@example.com");
	});

	it("refuses another application, issuer or signer, and an expired token", async () => {
		expect(await ask(newTeam(), { aud: ["b".repeat(64)] })).toBeNull();
		expect(await ask(newTeam(), { iss: "https://evil.cloudflareaccess.com" })).toBeNull();
		expect(await ask(newTeam(), {}, other.privateKey)).toBeNull();
		expect(await ask(newTeam(), { exp: Math.floor(Date.now() / 1000) - 60 })).toBeNull();
	});

	it("refuses when there is no token, or no application set", async () => {
		expect(await accessEmail(new Request("https://lrd.example.com/"), newTeam(), AUD, certs)).toBeNull();
		expect(await ask(newTeam(), {}, keys.privateKey, certs, "")).toBeNull();
	});

	it("does not take keys from a redirect", async () => {
		const redirecting: Fetch = async (_url, init) => {
			workersInit(init);
			expect(init?.redirect).toBe("manual");
			return new Response(null, { status: 302, headers: { Location: "https://evil.example/certs" } });
		};
		expect(await ask(newTeam(), {}, keys.privateKey, redirecting)).toBeNull();
	});
});

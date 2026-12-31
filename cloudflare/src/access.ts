// Who is signed in through Cloudflare Access (Google sign-in with an LEC
// account). Access puts its signed JWT in the Cf-Access-Jwt-Assertion
// header; it is checked here as well, so a request that reached the Worker
// some other way (workers.dev, a missing Access rule) is refused.

import { createLocalJWKSet, jwtVerify, type JSONWebKeySet } from "jose";
import type { Fetch } from "./oauth";

const certs = new Map<string, { at: number; set: ReturnType<typeof createLocalJWKSet> }>();

async function teamKeys(teamDomain: string, fetcher: Fetch, fresh: boolean) {
	const hit = certs.get(teamDomain);
	if (hit && !fresh && Date.now() - hit.at < 3600_000) return hit.set;
	const resp = await fetcher(`${teamDomain}/cdn-cgi/access/certs`, { redirect: "manual" });
	if (!resp.ok) throw new Error(`Access certs answered ${resp.status}`);
	const set = createLocalJWKSet((await resp.json()) as JSONWebKeySet);
	certs.set(teamDomain, { at: Date.now(), set });
	return set;
}

// The signed-in email (lower case), or null.
export async function accessEmail(request: Request, teamDomain: string, aud: string, fetcher: Fetch): Promise<string | null> {
	const jwt = request.headers.get("Cf-Access-Jwt-Assertion");
	if (!jwt || !teamDomain || !aud) return null;
	const verify = async (fresh: boolean) =>
		(await jwtVerify(jwt, await teamKeys(teamDomain, fetcher, fresh), { issuer: teamDomain, audience: aud, algorithms: ["RS256"] })).payload;
	try {
		let payload;
		try {
			payload = await verify(false);
		} catch {
			payload = await verify(true);
		}
		return typeof payload.email === "string" ? payload.email.toLowerCase() : null;
	} catch {
		return null;
	}
}

import { beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("cloudflare:workers", () => ({ DurableObject: class {}, WorkerEntrypoint: class {} }));

import worker, { config } from "../src/index";
import standing from "../src/mcp-standing.json";
import { mintAccessToken } from "../src/oauth";
import type { Env } from "../src/server";

const MCP = "https://mcp.example.com";
const passed: Request[] = [];
const env = {
	MCP_ORIGIN: MCP,
	EDITOR_ORIGIN: "https://lrd.example.com",
	ALLOWED_EMAIL_DOMAINS: "example.com",
	TRUSTED_ISSUERS: "",
	TOKEN_SECRET: "x".repeat(40),
	FILE_KEY: "y".repeat(40),
	LRD_SERVER: { getByName: () => ({ fetch: async (r: Request) => (passed.push(r), new Response("container")) }) },
} as unknown as Env;
let token = "";

beforeAll(async () => {
	const made = (await mintAccessToken("tech@example.com", "c", config(env), "interactive")) as any;
	token = typeof made === "string" ? made : made.access_token;
});

function ask(method: string, body: unknown = { jsonrpc: "2.0", id: 5, method, params: {} }, headers: Record<string, string> = {}) {
	passed.length = 0;
	return worker.fetch(
		new Request(`${MCP}/mcp`, {
			method: "POST",
			headers: { Authorization: `Bearer ${token}`, "Mcp-Method": method, "MCP-Protocol-Version": standing.protocol, ...headers },
			body: typeof body === "string" ? body : JSON.stringify(body),
		}),
		env,
	);
}

describe("questions the connector asks by itself", () => {
	it("are answered without the container", async () => {
		for (const method of ["server/discover", "tools/list", "prompts/list", "resources/list"]) {
			const resp = await ask(method);
			expect(resp.status).toBe(200);
			expect(await resp.json()).toEqual({ jsonrpc: "2.0", id: 5, result: (standing.results as any)[method] });
			expect(passed).toHaveLength(0);
		}
	});

	it("offer no stream of changes, and open none", async () => {
		expect(JSON.stringify(standing.results["server/discover"].capabilities)).not.toMatch(/listChanged|subscribe/);
		const resp = await ask("subscriptions/listen");
		expect(resp.status).toBe(404);
		expect(((await resp.json()) as any).error.code).toBe(-32601);
		expect(passed).toHaveLength(0);
	});

	it("still need a sign-in", async () => {
		const resp = await ask("tools/list", undefined, { Authorization: "Bearer nope" });
		expect(resp.status).toBe(401);
		expect(await resp.text()).not.toContain("list_shows");
	});
});

describe("everything else goes to the container, body and all", () => {
	it("a tool call", async () => {
		const call = { jsonrpc: "2.0", id: 6, method: "tools/call", params: { name: "list_shows", arguments: {} } };
		expect(await (await ask("tools/call", call)).text()).toBe("container");
		expect(await passed[0]!.json()).toEqual(call);
		expect(passed[0]!.headers.get("X-LRD-User")).toBe("tech@example.com");
	});

	it("another protocol version, a header that does not match, and a broken body", async () => {
		const call = { jsonrpc: "2.0", id: 6, method: "tools/call", params: { name: "delete_screen" } };
		await ask("tools/list", undefined, { "MCP-Protocol-Version": "2025-06-18" });
		expect(passed).toHaveLength(1);
		await ask("tools/list", call);
		expect(await passed[0]!.json()).toEqual(call);
		await ask("tools/list", "{nope");
		expect(await passed[0]!.text()).toBe("{nope");
	});
});

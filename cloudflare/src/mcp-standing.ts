// The questions Claude's connector asks by itself every few minutes (what is
// this server, which tools has it), answered here so they neither start the
// container nor keep it from stopping. The answers come from the server
// (mcp_server/standing_replies.py writes mcp-standing.json; CI checks it).
// Anything else, a tool call above all, goes to the container.

import { BodyTooLargeError, readBodyText } from "./files";
import standing from "./mcp-standing.json";

const RESULTS = standing.results as Record<string, unknown>;
// A stream that would tell of changes: there are none, and an open stream
// counts as use of the container.
const LISTEN = "subscriptions/listen";
const MAX_BYTES = 32 * 1024;

function reply(body: unknown, status: number) {
	return Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

// The answer, or the request to pass on (its body is read here).
export async function answerStanding(request: Request): Promise<Response | Request> {
	const method = request.headers.get("Mcp-Method") || "";
	if (request.method !== "POST" || !(method === LISTEN || Object.hasOwn(RESULTS, method))) return request;
	if (request.headers.get("MCP-Protocol-Version") !== standing.protocol) return request;
	let text: string;
	try {
		text = await readBodyText(request, MAX_BYTES);
	} catch (e) {
		if (e instanceof BodyTooLargeError) return reply({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Request body is too large." } }, 413);
		throw e;
	}
	const pass = () => new Request(request.url, { method: "POST", headers: request.headers, body: text });
	let msg: any;
	try {
		msg = JSON.parse(text);
	} catch {
		return pass();
	}
	// The server itself says what is wrong with a malformed one.
	if (msg?.jsonrpc !== "2.0" || msg.method !== method || !(typeof msg.id === "string" || typeof msg.id === "number")) return pass();
	if (method === LISTEN) return reply({ jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: "Method not found", data: method } }, 404);
	return reply({ jsonrpc: "2.0", id: msg.id, result: RESULTS[method] }, 200);
}

"""The MCP answers that never change while the server runs, for the Worker.

Claude's connector asks the hosted server what it is and which tools it has
every few minutes, with nobody using it. Each question used to reach the
container and start its ten idle minutes over, so it never stopped. The
Worker now answers these itself (cloudflare/src/mcp-standing.ts) from
cloudflare/src/mcp-standing.json, which this script writes by asking the
real server.

Write it again after changing a tool, its description or INSTRUCTIONS:

    python mcp_server/standing_replies.py           write the file
    python mcp_server/standing_replies.py --check   fail if it is out of date

Needs mcp 2.x and httpx (the container's own requirements have mcp).
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
OUT = os.path.join(os.path.dirname(HERE), 'cloudflare', 'src', 'mcp-standing.json')
PROTOCOL = '2026-07-28'
METHODS = ('server/discover', 'tools/list', 'prompts/list', 'resources/list')


def replies():
    from starlette.testclient import TestClient

    import lrd_hosted_mcp
    out = {}
    with TestClient(lrd_hosted_mcp.build_app()) as client:
        for method in METHODS:
            resp = client.post('/mcp', headers={
                'Accept': 'application/json, text/event-stream',
                'MCP-Protocol-Version': PROTOCOL, 'Mcp-Method': method,
            }, json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': {'_meta': {
                'io.modelcontextprotocol/protocolVersion': PROTOCOL,
                'io.modelcontextprotocol/clientInfo': {'name': 'standing-replies', 'version': '1'},
                'io.modelcontextprotocol/clientCapabilities': {}}}})
            body = resp.json()
            if resp.status_code != 200 or 'result' not in body:
                raise SystemExit(f'{method}: {resp.status_code} {resp.text[:300]}')
            out[method] = body['result']
    # The tools change only with a deploy. Offering to tell clients about
    # changes has them hold a stream open, which kept the container up.
    for what in out['server/discover']['capabilities'].values():
        what.pop('listChanged', None)
        what.pop('subscribe', None)
    return {'protocol': PROTOCOL, 'results': out}


def main():
    now = replies()
    if '--check' in sys.argv[1:]:
        with open(OUT, encoding='utf-8') as f:
            if json.load(f) != now:
                raise SystemExit('cloudflare/src/mcp-standing.json is out of date: '
                                 'run python mcp_server/standing_replies.py')
        print('mcp-standing.json is up to date')
        return
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(now, f, indent='\t', ensure_ascii=False, sort_keys=True)
        f.write('\n')
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()

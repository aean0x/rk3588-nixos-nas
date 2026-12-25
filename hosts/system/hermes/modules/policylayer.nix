# PolicyLayer MCP registry — the vetting gate for MCP servers (skill
# policylayer-mcp). Free single-server lookups, no auth, no secrets.
# Tools: search_registry, check_mcp_server, check_tool (+ get_change_events,
# licence-gated). Direct HTTP client like gbrain; no proxy hop needed.
#
# HELD DISABLED since 2026-11-11; the outage then got worse. 2026-11-10 09:18Z
# -> 502 ("Application failed to respond") on /mcp and /; each failed connect
# parked the server, the next reconcile re-added it, 102 cycles by 2026-11-11
# 05:14Z (kanban t_746469e6). Re-checked 2026-12-25 (kanban t_605994f0): the
# Railway app is deleted — /mcp, /, /v0/servers and /v1/registry/* all answer
# 404 {"status":"error","code":404,"message":"Application not found"} with
# `x-railway-fallback: true`; mcp.policylayer.com/mcp (a different product,
# 401 in November) is 404 too; policylayer.com serves a frozen snapshot
# ("Records are no longer updated"); Glama lists both connectors Unhealthy at
# 0.0% uptime. While enabled the client retries the handshake every ~5 min
# (~1k agent.log lines/day) for an outage that is not ours.
#
# Reopen: the probe must show the MCP application ALIVE, not merely a non-5xx.
# `curl -sS -o /dev/null -w '%{http_code}' https://api.policylayer.com/mcp`
# answering 404 with `Application not found` is the platform's app-gone page
# and is NOT recovery. Require a real MCP response: POST an `initialize`
# JSON-RPC to /mcp (Accept: application/json, text/event-stream) and get back
# an MCP-shaped reply (JSON-RPC body, or an auth/session challenge from the MCP
# app itself); then set `enabled = true;` here and deploy. While held, one-off
# lookups go through policylayer.com/registry — a frozen November-2026
# snapshot, stale evidence only; retire-or-replace is with Ian. A hand edit to
# `mcp_servers.policylayer-mcp.enabled` in the live config.yaml does NOT hold:
# activation deep-merges `settings` into config.yaml and re-asserts every key a
# declared server owns (`mcpServerType` defaults `enabled = true`), the reason
# the idealo hold lives in its module too.
{
  services.hermes-agent.mcpServers.policylayer-mcp = {
    url = "https://api.policylayer.com/mcp";
    connect_timeout = 60;
    timeout = 120;
    enabled = false;
  };
}

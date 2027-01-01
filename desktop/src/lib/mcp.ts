export const MCP_CLAUDE_CURSOR_SNIPPET = `{
  "mcpServers": {
    "research-loop": {
      "command": "research-loop",
      "args": ["mcp"]
    }
  }
}`;

export const MCP_CODEX_SNIPPET = `[mcp_servers.research-loop]
command = "research-loop"
args = ["mcp"]`;

export const MCP_HTTP_SNIPPET = `{
  "mcpServers": {
    "research-loop": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}`;

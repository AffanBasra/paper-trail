"""How the analyst agent reaches the warehouse: safe-warehouse-mcp, as a read-only role.

The agent never gets a database connection of its own. It gets one MCP server, started
as a child process and logged in as the role's read-only Postgres user. What that role
may read is decided by Postgres (db/migrations/002_roles.sql); the schema allowlist
below only keeps the agent from wandering into schemas it could not read anyway.
"""

import os
import sys

ROLES = {
    # role: (Postgres user, env var with its connection URL, schemas it reads)
    "finance": ("pt_finance", "WAREHOUSE_FINANCE_URL", ["core", "trail"]),
    "procurement": ("pt_procurement", "WAREHOUSE_PROCUREMENT_URL", ["procurement"]),
}


def server_config(role: str) -> dict:
    """The safe-warehouse-mcp server for one role, as an MCP stdio server config.

    The same dict works for the Claude Agent SDK (`mcp_servers={"warehouse": ...}`) and
    for any other MCP client.
    """
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; choose from {', '.join(ROLES)}")
    _user, var, schemas = ROLES[role]
    url = os.environ.get(var)
    if not url:
        raise RuntimeError(f"{var} is not set (see .env.example)")
    return {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "warehouse_mcp"],
        "env": {"WAREHOUSE_DSN": url, "WAREHOUSE_ALLOWED_SCHEMAS": ",".join(schemas)},
    }

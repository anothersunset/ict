# HTN-Agent Workspace Engineering Rules

## 1. Platform & Container Integration Verification (Mandatory)
Whenever creating, editing, or documenting integrations with Nexent, MCP servers, A2A services, Docker Compose stacks, or sandboxed Skill packages, **never rely solely on in-process mocks (`use_live_services=False`), `sys.path` repo shortcuts, or syntax checks (`py_compile`) to declare success**:

1. **Inspect Actual Runtime Source First**:
   - Before writing Skill instructions, tool wrappers, or UI setup guides, verify the target platform's actual tool schema, execution backend, and UI gating in local source (e.g., `nexent/sdk/.../run_skill_script_tool.py`, `nexent/frontend/.../ToolManagement.tsx`).
   - Respect runtime capability boundaries: Nexent's `run_skill_script` runs inside an offline isolated container (`nexent-runtime-sandbox`); never place HTTP/MCP/A2A network calls inside Skill sandbox scripts—route those through native MCP tools or external A2A collaborators executed by the networked `nexent-runtime`.
2. **Verify Real Container Network & Mount Topology**:
   - Inspect container networks, bind mounts, and Python import precedence (`docker inspect`, `docker network inspect`) to ensure paths work across Windows/Docker Desktop restarts (prefer persistent host mounts over ephemeral WSL bind hashes) and container-to-container hostnames resolve on `nexent_network`.
3. **Run Real Isolated & Target-Container Smoke Tests**:
   - Any standalone/Skill script packaged for sandbox execution must pass an isolated sub-process test (`python3 -I <script>` from a blank temp directory with zero repo `PYTHONPATH`) and, when the target container (`nexent-runtime-sandbox` / `nexent-mcp`) is running, be smoke-tested directly inside that real container before reporting completion.

## 2. Repository Invariants
- Use `pathlib.Path.write_text` / `write_bytes` for Python file writes (avoid `open(..., 'w')`).
- Do not modify or delete baseline Neo4j graph versions `gv0-dev` or `gv1-rc2`.
- Use `trust_env=False` for internal/domestic HTTP requests, and keep secrets only in environment variables or `deployment/.env`.

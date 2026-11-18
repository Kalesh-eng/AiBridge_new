"""AIBridge agent engine — makes the Data Team and Company Team actually work.

Wired into main.py:

    from agent_engine import runtime as agent_runtime, router as agent_engine_router
    app.include_router(agent_engine_router)

    @app.on_event("startup")
    async def start_agents():
        await agent_runtime.start()

It uses the existing ai_agents / agent_tasks / hil_queue / agent_comms tables
and pushes live updates over the existing /ws/agents socket, so Mission
Control and the Virtual Office show agents working in real time.
"""
from .api import router
from .base import AgentError, BaseAgent, Done, Handoff, NeedApproval
from .runtime import AgentRuntime, runtime

__all__ = ["router", "runtime", "AgentRuntime", "BaseAgent", "Done", "Handoff", "NeedApproval", "AgentError"]
__version__ = "1.0.0"

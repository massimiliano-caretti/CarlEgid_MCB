/**
 * The lists of the chat bar's agent buttons (split from lib/render.js, the owner 2026-12-10): Agents-L's menu with no
 * agent at work (the agents ready to use, GET /api/agents) and Agents-W's list of web agents (GET /api/system/mcp-web,
 * as the browser's interface/js/components/web_agents.js). create({identity, formatDuration}) takes render.js's text
 * and duration helpers; render.js re-exports what it returns. Pure functions: tested with `node --test`.
 */

"use strict";

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CarlEgidAgentLists = api;
}(typeof self !== "undefined" ? self : this, () => {
  function create({ identity, formatDuration }) {
    // ---------------------------------------------------------------------------
    // Agents-L with no agent at work (the owner, 2026-12-10): the agents ready to use, from GET /api/agents
    // (built_in: the specialists CarlEgid starts by itself; agents: the custom ones; domain_agents)
    // ---------------------------------------------------------------------------

    const BUILT_IN_AGENT_TEXTS = {
      coder: (t) => t("writes, runs, tests and fixes code"),
      researcher: (t) => t("Internet research with its sources"),
      documents: (t) => t("documents: PDF, Word, presentations, spreadsheets"),
      media: (t) => t("images, video and audio"),
      computer: (t) => t("operates the desktop, programs and files"),
      email: (t) => t("reads and writes emails"),
    };

    /** Rows {name, task} of the agents ready to use: data {builtIn: [name], custom: [{name, description}],
     * domain: [{name, description}]}. */
    function availableAgentRows(data, t = identity) {
      const list = (value) => (Array.isArray(value) ? value : []);
      const builtIn = t("built-in agent");
      return [
        ...list(data && data.builtIn).map((name) => ({ name: `${name} · ${builtIn}`,
          task: BUILT_IN_AGENT_TEXTS[name] ? BUILT_IN_AGENT_TEXTS[name](t) : "" })),
        ...list(data && data.custom).map((agent) => ({ name: `${agent.name} · ${t("custom agent")}`,
          task: String(agent.description || "") })),
        ...list(data && data.domain).map((agent) => ({ name: `${agent.name} · ${builtIn}`,
          task: String(agent.description || "") })),
      ];
    }

    // ---------------------------------------------------------------------------
    // Agents-W's list (GET /api/system/mcp-web, engine/integrations/mcp_web_servers.py), as the browser's web_agents.js
    // ---------------------------------------------------------------------------

    function webAgentRole(role, t) {
      if (role === "search") return t("web search");
      if (role === "registry") return t("finds MCP servers");
      if (role === "connector") return t("connector");
      return String(role || "");
    }

    function webAgentState(state, t) {
      if (state === "off") return t("off");
      if (state === "idle") return t("idle");
      if (state === "in_use") return t("in use now");
      return String(state || "");
    }

    /** Rows {id, name, reach, used, state, stateKey, doing}; now: the engine clock of the answer (seconds). */
    function webAgentRows(agents, now = 0, t = identity) {
      return (Array.isArray(agents) ? agents : []).filter((agent) => agent && agent.id).map((agent) => {
        const role = webAgentRole(agent.role, t);
        const doing = (Array.isArray(agent.doing) ? agent.doing : []).join(", ");
        return {
          id: String(agent.id),
          name: role ? `${agent.name} · ${role}` : String(agent.name || ""),
          reach: String(agent.reach || ""),
          used: typeof agent.last_at === "number"
            ? t("used {time} ago", { time: formatDuration(Math.max(0, Number(now) - agent.last_at)) })
            : t("never used"),
          state: webAgentState(agent.state, t),
          stateKey: String(agent.state || ""),
          doing: agent.state !== "in_use" ? ""
            : doing ? t("Now: {what}", { what: doing }) : t("Now: talking to the server"),
        };
      });
    }

    return { availableAgentRows, webAgentRows };
  }

  return { create };
}));

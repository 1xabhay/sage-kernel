// The gate (plan C16, C17, D2): Cedar policies, checked on the release path. Spike F1 measured the web build
// in workerd: about 0.1 ms a decision, 1.43 MiB gzipped in the bundle.
// What this proves: the policies below validate against the schema, and the I3 test checks every case.
// It does not prove the wiring; I1 and I2 test that.
import { initSync, isAuthorized, validate } from "@cedar-policy/cedar-wasm/web";
import wasm from "@cedar-policy/cedar-wasm/web/cedar_wasm_bg.wasm";
import type { Action } from "./types";

export type Principal = "visitor" | "agent" | "owner";
const TYPE: Record<Principal, string> = { visitor: "Visitor", agent: "Agent", owner: "Owner" };

export const SCHEMA = `
entity Visitor, Agent, Owner, Ask;
action reply_draft, propose_times, send_email, book_meeting appliesTo {
  principal: [Visitor, Agent, Owner],
  resource: Ask,
  context: { approved: Bool },
};
`;

// Drafting and proposing stay inside Sage. Anything that goes out needs the owner, and the owner's approval.
export const POLICIES = `
permit (principal, action in [Action::"reply_draft", Action::"propose_times"], resource is Ask);
permit (principal is Owner, action in [Action::"send_email", Action::"book_meeting"], resource is Ask)
  when { context.approved };
forbid (principal, action in [Action::"send_email", Action::"book_meeting"], resource)
  unless { principal is Owner && context.approved };
`;

let ready = false;
function init() {
  if (!ready) initSync({ module: wasm });
  ready = true;
}

export function decide(principal: Principal, action: Action, approved: boolean): "allow" | "deny" {
  init();
  const answer = isAuthorized({
    principal: { type: TYPE[principal], id: "x" },
    action: { type: "Action", id: action },
    resource: { type: "Ask", id: "x" },
    context: { approved },
    policies: { staticPolicies: POLICIES },
    entities: [],
    schema: SCHEMA,
  });
  return answer.type === "success" ? answer.response.decision : "deny"; // an error never allows
}

export function validationErrors(): unknown[] {
  init();
  const answer = validate({ schema: SCHEMA, policies: { staticPolicies: POLICIES } });
  return answer.type === "success" ? answer.validationErrors : answer.errors;
}

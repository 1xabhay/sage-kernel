// I3: the whole gate table. Only the owner, with approved = true, may send an email or book a meeting.
import { describe, expect, it } from "vitest";
import { decide, validationErrors, type Principal } from "../src/gate";
import type { Action } from "../src/types";

const principals: Principal[] = ["visitor", "agent", "owner"];
const actions: Action[] = ["reply_draft", "propose_times", "send_email", "book_meeting"];

describe("gate (I3)", () => {
  it("the policies validate against the schema with 0 errors", () => {
    expect(validationErrors()).toEqual([]);
  });

  for (const p of principals)
    for (const a of actions)
      for (const approved of [true, false]) {
        const goesOut = a === "send_email" || a === "book_meeting";
        const want = !goesOut || (p === "owner" && approved) ? "allow" : "deny";
        it(`${p} ${a} approved=${approved} -> ${want}`, () => {
          expect(decide(p, a, approved)).toBe(want);
        });
      }
});

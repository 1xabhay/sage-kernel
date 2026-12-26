// Call screening (owner, 2026-12-26): strangers tell Sage why they reach out, and Sage tells the owner.
// The visitor chat never offers times. Only the draft the owner approves does, from the about.md "Hours:"
// line alone. No calendar is read: the Intake object has no alarm and no calendar fetch.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { describe, expect, it } from "vitest";
import { TRIAGE_LINE } from "../src/triage";
import { Intake } from "../src/index";
import type { Message } from "../src/model";

const SLOT = /^- \w{3} \d/m;

// One chat turn and one draft; the model prompts, triage left out.
async function prompts(about: string, name: string): Promise<{ chat: string; draft: string }> {
  const seen: Message[][] = [];
  await runInDurableObject(env.INTAKE.get(env.INTAKE.idFromName(name)), async (o: Intake, state) => {
    o.about = about;
    o.complete = async (m) => (seen.push(m), 'Noted.\nASK {"from":"Ann","want":"a call","urgency":"normal"}');
    const sid = o.openSession(`ip-${name}`, Date.now())!;
    await o.chat(sid, "When is the owner free?", Date.now(), "https://intake.example");
    await o.ensureDraft(String(state.storage.sql.exec("SELECT id FROM asks").one().id));
  });
  const [chat, draft] = seen.filter((m) => !m[0].content.startsWith(TRIAGE_LINE)).map((m) => m[0].content);
  return { chat, draft };
}

describe("times go out only in a reply the owner approves", () => {
  it("the chat offers no times and asks which times suit the visitor", async () => {
    const { chat } = await prompts("# About\nHours: Mon-Fri 09:00-17:00 America/New_York\n", "screen-chat");
    expect(chat).not.toContain("The owner is free");
    expect(chat).not.toMatch(SLOT);
    expect(chat).toContain("which times suit them");
  });

  it("the draft gets up to 3 times from the Hours line, next 7 days only", async () => {
    // Mon and Wed: 7 days hold 1 or 2 of them (today may be past), 14 days would hold 3.
    const { draft } = await prompts("# About\nHours: Mon,Wed 09:00-17:00 America/New_York\n", "screen-draft");
    expect(draft).toContain("The owner is free at these times (America/New_York):");
    const n = draft.split("\n").filter((l) => SLOT.test(l)).length;
    expect(n).toBeGreaterThanOrEqual(1);
    expect(n).toBeLessThanOrEqual(2);
  });

  it("with no Hours line the draft has no times", async () => {
    const { draft } = await prompts("# About\nI build Sage.\n", "screen-none");
    expect(draft).not.toMatch(SLOT);
  });

  it("no calendar is fetched or cached", () => {
    expect("alarm" in Intake.prototype).toBe(false);
    expect("calendar" in Intake.prototype).toBe(false);
  });
});

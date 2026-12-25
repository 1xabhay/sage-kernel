// The records every lane shares. Visitor and agent text is data: it fills these fields and is never a rule.
import { z } from "zod";

// One ask, from a visitor (chat box) or an agent (MCP door). `from` and `contact` are what the sender
// claims: unverified, and shown as "claims to be".
export const Ask = z.object({
  id: z.string(),
  door: z.enum(["visitor", "agent"]),
  from: z.string().max(200),
  contact: z.string().max(200).optional(),
  want: z.string().max(2000),
  urgency: z.enum(["low", "normal", "urgent"]),
  createdAt: z.number().int(), // ms since the epoch
});
export type Ask = z.infer<typeof Ask>;

// What the gate decides on (plan I3).
export type Action = "reply_draft" | "propose_times" | "send_email" | "book_meeting";

// A server-side approval (plan C2): made only by an owner-authenticated POST, used once, bound to one ask,
// one action and the hash of the draft, and void after expiresAt.
export type Approval = {
  askId: string;
  action: Action;
  draftHash: string; // hex SHA-256 of the exact draft approved
  createdAt: number;
  expiresAt: number; // createdAt + 24 h
  usedAt: number | null;
};

// The urgent push to the owner's phone through ntfy (plan C4, C5, D1), from both doors. The message holds
// only the ask id: no visitor text, no token, no secret, because anyone who knows the topic can read it,
// and ntfy.sh keeps it for about 12 h. The one button is a `view` link to the owner page, which asks for
// owner auth; it never approves by itself.
import { take } from "./db";
import { send } from "./effects";

// For the whole Worker, so a flood of urgent asks from many lines cannot flood the phone.
export const URGENT_PUSHES_PER_DAY = 10;

// At most one push per ask a day, and URGENT_PUSHES_PER_DAY in all. The caps are taken before the send,
// in one synchronous step of the DO.
export async function pushUrgent(sql: SqlStorage, env: Cloudflare.Env, origin: string, id: string, now: number) {
  const topic = env.SAGE_INTAKE_NTFY_TOPIC;
  if (!topic || !take(sql, `push:${id}`, now, 1) || !take(sql, "push", now, URGENT_PUSHES_PER_DAY)) return;
  try {
    const res = await send(env, "https://ntfy.sh/", {
      method: "POST",
      // ntfy.sh limits anonymous senders by IP, and Workers share theirs (live: 429). A token sends as the
      // owner's account, and lets the owner reserve the topic so no one else can read or post to it.
      headers: {
        "content-type": "application/json",
        ...(env.SAGE_INTAKE_NTFY_TOKEN ? { authorization: `Bearer ${env.SAGE_INTAKE_NTFY_TOKEN}` } : {}),
      },
      body: JSON.stringify({
        topic,
        message: `Urgent ask #${id}`,
        priority: 5,
        tags: ["urgent"],
        actions: [{ action: "view", label: "Open", url: `${origin}/owner/ask/${id}` }],
      }),
    });
    if (!res.ok) console.warn("ntfy push failed", res.status);
  } catch (e) {
    // The ask is already saved, and the owner list and the home pull still show it.
    console.warn("ntfy push failed", (e as Error).name);
  }
}

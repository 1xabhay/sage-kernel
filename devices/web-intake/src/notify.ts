// The urgent push to the owner's phone through ntfy (plan C4, C5, D1). The message holds only the ask id:
// no visitor text, no token, no secret, because anyone who knows the topic can read it, and ntfy.sh keeps
// it for about 12 h. The one button is a `view` link to the owner page, which asks for owner auth; it
// never approves by itself.
export async function notifyUrgent(topic: string | undefined, origin: string, id: string) {
  if (!topic) return;
  try {
    const res = await fetch("https://ntfy.sh/", {
      method: "POST",
      headers: { "content-type": "application/json" },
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
    // The ask is already saved, and the home pull still shows it.
    console.warn("ntfy push failed", (e as Error).name);
  }
}

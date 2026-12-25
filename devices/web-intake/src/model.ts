// The only way to a model (plan C14). Every caller takes a Complete, so tests pass this stub and the Worker
// passes the Workers AI one (lane L3), behind the same type.
export type Message = { role: "system" | "user" | "assistant"; content: string };
export type Complete = (messages: Message[]) => Promise<string>;

// Deterministic, no network: the same reply whatever the messages say.
export const complete: Complete = async () => "Thank you. I have noted what you need, and I will pass it on.";

// The Worker's model: Workers AI on the owner's free tier (plan F7 measures it).
export const MODEL = "@cf/meta/llama-3.1-8b-instruct-fp8-fast";
// The urgency triage only: the owner chose it on 2026-12-25, as only this size met the pass line of
// evals/urgency (RESULT.md). The chat and the draft stay on MODEL.
export const TRIAGE_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast";
export const workersAi =
  (ai: Ai, model: string = MODEL): Complete =>
  async (messages) => {
    const out = (await ai.run(model as keyof AiModels, { messages, max_tokens: 300 })) as { response?: unknown };
    return responseText(out.response);
  };

// Workers AI hands back JSON-looking output already parsed, as an object (urgency eval, run 1).
export function responseText(r: unknown): string {
  if (typeof r === "string") return r;
  if (r && typeof r === "object") return JSON.stringify(r);
  throw new Error("no response");
}

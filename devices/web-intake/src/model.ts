// The only way to a model (plan C14). Every caller takes a Complete, so tests pass this stub and the Worker
// passes the Workers AI one (lane L3), behind the same type.
export type Message = { role: "system" | "user" | "assistant"; content: string };
export type Complete = (messages: Message[]) => Promise<string>;

// Deterministic, no network: the same reply whatever the messages say.
export const complete: Complete = async () => "Thank you. I have noted what you need, and I will pass it on.";

// The Worker's model: Workers AI on the owner's free tier (plan F7 measures it).
export const MODEL = "@cf/meta/llama-3.1-8b-instruct-fp8-fast";
export const workersAi =
  (ai: Ai): Complete =>
  async (messages) => {
    const out = (await ai.run(MODEL, { messages, max_tokens: 300 })) as { response?: string };
    if (typeof out.response !== "string") throw new Error("no response");
    return out.response;
  };

// The only way to a model (plan C14). Every caller takes a Complete, so tests pass this stub and the Worker
// passes the Workers AI one (lane L3), behind the same type.
export type Message = { role: "system" | "user" | "assistant"; content: string };
export type Complete = (messages: Message[]) => Promise<string>;

// Deterministic, no network: the same reply whatever the messages say.
export const complete: Complete = async () => "Thank you. I have noted what you need, and I will pass it on.";

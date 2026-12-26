// I2 at run time: a fetch that does not come from effects.send() fails the test. The scan in effects.test.ts
// reads text, so it misses a disguised call such as globalThis["fe" + "tch"]; this check sees the call.
// send() sets globalThis.__sageIntakeSend for the length of its own fetch call. Each test gets a spy on
// fetch, and a test's own vi.spyOn(globalThis, "fetch") returns this same spy, so every implementation a
// test gives it (mockImplementation, mockResolvedValue, ...) is wrapped by the check too.
import { afterEach, beforeEach, expect, vi } from "vitest";

const outside: string[] = [];
const g = globalThis as { __sageIntakeSend?: boolean };

// The calls since the last read, and forgets them: for a test that makes one on purpose.
export const takeOutside = () => outside.splice(0);

let spy: ReturnType<typeof vi.spyOn<typeof globalThis, "fetch">> | undefined;

beforeEach(() => {
  const real = globalThis.fetch;
  spy = vi.spyOn(globalThis, "fetch");
  const set = spy.mockImplementation.bind(spy);
  spy.mockImplementation = (fn) =>
    set(function (this: unknown, ...args: Parameters<typeof fetch>) {
      if (!g.__sageIntakeSend) outside.push(args[0] instanceof Request ? args[0].url : String(args[0]));
      return fn.apply(this, args);
    });
  spy.mockImplementation(real);
});

afterEach(() => {
  spy?.mockRestore();
  expect(takeOutside(), "a fetch that did not come from effects.send()").toEqual([]);
});

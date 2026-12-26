// The spam flag on asks (evals/spam): an older asks table gains the column, and the home pull carries it.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { expect, it } from "vitest";
import { addAsk, migrate } from "../src/db";
import { asksAfter } from "../src/asks";

it("migrate adds spam to an asks table made before it, keeping the rows; twice is fine", async () => {
  await runInDurableObject(env.INTAKE.getByName(`spam-db-${Math.random()}`), async (_o, { storage: { sql } }) => {
    sql.exec("DROP TABLE asks");
    sql.exec(`CREATE TABLE asks (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, token TEXT UNIQUE NOT NULL,
      reply_hash TEXT UNIQUE, channel TEXT NOT NULL, sender TEXT NOT NULL, contact TEXT, body TEXT NOT NULL, urgency TEXT NOT NULL,
      draft TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL)`);
    sql.exec("INSERT INTO asks (id, token, channel, sender, body, urgency, created_at) VALUES ('old', 't', 'visitor', 'Ann', 'b', 'normal', 1)");
    migrate(sql);
    migrate(sql);
    expect(sql.exec("SELECT spam FROM asks WHERE id = 'old'").one().spam).toBe(0);
  });
});

it("the home pull says which asks are spam", async () => {
  await runInDurableObject(env.INTAKE.getByName(`spam-pull-${Math.random()}`), async (_o, { storage: { sql } }) => {
    addAsk(sql, { id: "a", door: "agent", from: "x", want: "w", urgency: "normal", createdAt: 1 });
    sql.exec("UPDATE asks SET spam = 1");
    expect(asksAfter(sql, 0).asks[0]).toMatchObject({ id: "a", spam: true });
  });
});

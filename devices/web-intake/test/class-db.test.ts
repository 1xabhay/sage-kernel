// The class of an ask (evals/round2): an older asks table with the spam flag gains the class, keeping its
// rows (spam = 1 becomes spam), and the home pull carries the class.
import { env } from "cloudflare:workers";
import { runInDurableObject } from "cloudflare:test";
import { expect, it } from "vitest";
import { addAsk, migrate } from "../src/db";
import { asksAfter } from "../src/asks";

it("migrate turns the spam flag into the class, keeping the rows; twice is fine", async () => {
  await runInDurableObject(env.INTAKE.getByName(`class-db-${Math.random()}`), async (_o, { storage: { sql } }) => {
    sql.exec("DROP TABLE asks");
    sql.exec(`CREATE TABLE asks (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, token TEXT UNIQUE NOT NULL,
      reply_hash TEXT UNIQUE, channel TEXT NOT NULL, sender TEXT NOT NULL, contact TEXT, body TEXT NOT NULL, urgency TEXT NOT NULL,
      draft TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL)`);
    sql.exec("ALTER TABLE asks ADD COLUMN spam INTEGER NOT NULL DEFAULT 0");
    sql.exec("INSERT INTO asks (id, token, channel, sender, body, urgency, created_at, spam) VALUES ('s', 't1', 'visitor', 'Seo', 'b', 'normal', 1, 1)");
    sql.exec("INSERT INTO asks (id, token, channel, sender, body, urgency, created_at) VALUES ('n', 't2', 'visitor', 'Ann', 'b', 'normal', 1)");
    migrate(sql);
    migrate(sql);
    expect(sql.exec("SELECT id, class FROM asks ORDER BY id").toArray()).toEqual([{ id: "n", class: "needs_you" }, { id: "s", class: "spam" }]);
    expect(sql.exec("SELECT 1 FROM pragma_table_info('asks') WHERE name = 'spam'").toArray()).toHaveLength(0);
  });
});

it("a new ask is needs_you; the home pull says the class", async () => {
  await runInDurableObject(env.INTAKE.getByName(`class-pull-${Math.random()}`), async (_o, { storage: { sql } }) => {
    addAsk(sql, { id: "a", door: "agent", from: "x", want: "w", urgency: "normal", createdAt: 1 });
    expect(asksAfter(sql, 0).asks[0]).toMatchObject({ id: "a", class: "needs_you" });
    sql.exec("UPDATE asks SET class = 'pitch'");
    expect(asksAfter(sql, 0).asks[0]).toMatchObject({ id: "a", class: "pitch" });
  });
});

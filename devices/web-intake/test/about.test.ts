import { describe, expect, it } from "vitest";
import { publicAbout } from "../src/visitor";

// The private part of about.md never reaches the model, however the owner writes its heading.
describe("publicAbout", () => {
  const body = "I build Sage.";
  for (const heading of ["## Private", "## private", "# Private", "### Private notes", "  ## PRIVATE", "##Private"]) {
    it(`cuts at "${heading}"`, () => {
      expect(publicAbout(`# About\n\n${body}\n\n${heading}\n\nSECRET-NOTE\n`)).toBe(`# About\n\n${body}`);
    });
  }
  it("does not cut at a word that only starts like it", () => {
    expect(publicAbout("# About\n\n## Privateer stories\n\nok")).toContain("ok");
  });
  it("with no private heading, the whole text is public", () => {
    expect(publicAbout(`# About\n\n${body}`)).toBe(`# About\n\n${body}`);
  });
});

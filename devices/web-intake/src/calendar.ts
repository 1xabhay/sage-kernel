// Lane L2 (red): the surface only. The next commit fills it in.
export type Interval = { start: number; end: number };
export type Hours = { start: string; end: string; days: number[] };
export function stripped(_ics: string): { getAllProperties(): { name: string }[] }[] { return []; }
export function busy(_ics: string, _from: number, _to: number, _tz: string): Interval[] { return []; }
export function freeSlots(_b: Interval[], _o: { from: number; days: number; tz: string; hours: Hours; minutes: number; max?: number }): Interval[] { return []; }
export function hours(_about: string): { tz: string; hours: Hours } | null { return null; }

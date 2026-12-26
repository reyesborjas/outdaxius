// Departures a traveller can still book: in the future, not called off, soonest first.
export const bookableSchedules = (rows) =>
  (Array.isArray(rows) ? rows : [])
    .filter((s) => new Date(s.start_time).getTime() > Date.now() && s.status !== "canceled")
    .sort((a, b) => new Date(a.start_time) - new Date(b.start_time));

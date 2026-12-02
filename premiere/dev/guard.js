// Dev-only: edit helpers run ONLY on the StyleCut test copy, never on a user's own project (live: UDT once loaded the
// plugin into Premiere Beta, where the user's original project was open).
const ppro = require("premierepro");

async function requireTestCopy() {
  const proj = await ppro.Project.getActiveProject();
  if (!proj || !/StyleCut 27\.0 copy/.test(proj.path || "")) {
    throw new Error(`refusing: active project is not the StyleCut test copy (${proj && proj.path})`);
  }
  return proj;
}

module.exports = { requireTestCopy };

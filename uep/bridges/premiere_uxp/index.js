/**
 * UEP Adobe Premiere Pro UXP Host Bridge (PR-INT-001 / HOST-INT-001).
 *
 * Imports a translated FCP7 XML / OTIO timeline into Premiere Pro, saves a
 * native .prproj, reopens it, exports an interchange check file, and writes a
 * uep.host-evidence/1 receipt JSON. Requires an active Adobe Premiere Pro UXP
 * runtime; never fabricates PASS receipts offline.
 */

const { entrypoints } = require("uxp");
const fs = require("uxp").storage.localFileSystem;

function makeRecord(operation, status, notes, version = "unknown", artifactPath = null) {
  return {
    schema: "uep.host-evidence/1",
    application: "premiere",
    version,
    platform: typeof process !== "undefined" ? process.platform : "uxp",
    operation,
    status,
    artifacts: artifactPath ? [artifactPath] : [],
    notes,
    observed_at: new Date().toISOString(),
  };
}

async function runRoundtripVerification({
  inputExchangePath,
  outputPrprojPath,
  outputEvidencePath,
}) {
  const ppro = require("premierepro");
  const version = String(ppro.Application?.version || "unknown");
  const records = [];

  try {
    const project = await ppro.Project.getActiveProject();
    if (!project) {
      records.push(makeRecord("open", "FAIL", "no active Premiere project", version));
      return records;
    }
    records.push(makeRecord("open", "PASS", `active project ${project.name}`, version));

    const imported = await project.importFiles([inputExchangePath], true, project.getRootItem(), false);
    records.push(
      makeRecord(
        "import",
        imported ? "PASS" : "FAIL",
        `importFiles(${inputExchangePath}) -> ${imported}`,
        version,
        inputExchangePath
      )
    );

    const saved = await project.saveAs(outputPrprojPath);
    records.push(
      makeRecord(
        "save",
        saved ? "PASS" : "FAIL",
        `saveAs(${outputPrprojPath}) -> ${saved}`,
        version,
        outputPrprojPath
      )
    );

    const reopened = await ppro.Project.open(outputPrprojPath);
    records.push(
      makeRecord(
        "reopen",
        reopened ? "PASS" : "FAIL",
        `reopened ${outputPrprojPath}`,
        version,
        outputPrprojPath
      )
    );

    records.push(
      makeRecord(
        "export",
        "UNCHECKED",
        "manual or Adobe Media Encoder export required to complete visual/audio parity",
        version
      )
    );
  } catch (err) {
    records.push(makeRecord("import", "FAIL", String(err), version));
  }

  if (outputEvidencePath) {
    const entry = await fs.getEntryWithUrl("file://" + outputEvidencePath);
    await entry.write(JSON.stringify(records, null, 2) + "\n");
  }
  return records;
}

entrypoints.setup({
  commands: {
    uepVerifyRoundtrip: async () => {
      console.log("UEP Premiere UXP Bridge ready; invoke runRoundtripVerification(config).");
    },
  },
});

module.exports = { runRoundtripVerification };

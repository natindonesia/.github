import { Plugin } from "@opencode/plugin"
import fs from "node:fs"
import path from "node:path"

const VERDICTS = ["PASS", "PASS WITH ISSUES", "FAIL", "PARTIAL"] as const

export default Plugin.define({
  id: "qa",
  async setup(ctx) {
    const evidence = path.resolve(String(ctx.options.evidenceDir ?? ""))

    await ctx.tool.transform((editor) => {
      editor.add({
        name: "submit_report",
        description:
          "Submit the finished QA report. Call this once, as the last thing you do. " +
          "It is rejected -- and you should fix it and call again -- if a cited file does " +
          "not exist inside the evidence directory, if there is no observation, or if an " +
          "observation cites nothing.",
        options: { codemode: false },
        input: {
          type: "object",
          properties: {
            verdict: { type: "string", enum: VERDICTS },
            intent: { type: "string", description: "One sentence: what the change set out to do." },
            observations: {
              type: "array",
              minItems: 1,
              items: {
                type: "object",
                properties: {
                  did: { type: "string", description: "What you did, reproducibly." },
                  happened: { type: "string", description: "What happened. No opinion." },
                  evidence: {
                    type: "array",
                    minItems: 1,
                    items: { type: "string" },
                    description: "Paths relative to the evidence directory.",
                  },
                },
                required: ["did", "happened", "evidence"],
                additionalProperties: false,
              },
            },
            judgement: { type: "string", description: "What the observations mean." },
            rests_on: {
              type: "array",
              minItems: 1,
              items: { type: "integer" },
              description: "Observation numbers this judgement cites.",
            },
            not_verified: {
              type: "array",
              items: { type: "string" },
              description: "What you could not exercise, and why.",
            },
            first_look: { type: "string", description: "What a reviewer should look at first." },
            appendix_md: { type: "string" },
          },
          required: ["verdict", "intent", "observations", "judgement", "rests_on", "first_look"],
          additionalProperties: false,
        },
        execute: async (raw) => {
          const r = raw as any
          const bad: string[] = []

          if (!VERDICTS.includes(r.verdict)) bad.push(`verdict must be one of ${VERDICTS.join(", ")}`)
          for (const [i, o] of r.observations.entries()) {
            if (!o.evidence?.length) bad.push(`observation ${i + 1} cites no evidence`)
            for (const e of o.evidence ?? []) {
              const p = path.resolve(evidence, e)
              if (!p.startsWith(evidence + path.sep)) bad.push(`observation ${i + 1}: ${e} is outside the evidence directory`)
              else if (!fs.existsSync(p)) bad.push(`observation ${i + 1}: ${e} does not exist`)
            }
          }
          for (const n of r.rests_on ?? []) {
            if (n < 1 || n > r.observations.length) bad.push(`rests_on ${n} is not an observation number`)
          }

          if (bad.length) throw new Error("REJECTED, fix these and call again:\n- " + bad.join("\n- "))

          const md = [
            `## QA Report: ${r.verdict}`,
            "",
            `**Intent** ${r.intent}`,
            "",
            "### Observations",
            "",
            ...r.observations.map(
              (o: any, i: number) =>
                `${i + 1}. ${o.did} — ${o.happened}\n   ${o.evidence.map((e: string) => `[${path.basename(e)}](${e})`).join(" ")}`,
            ),
            "",
            "### Judgement",
            "",
            `${r.judgement} _(observations ${r.rests_on.join(", ")})_`,
            "",
            "### Not verified",
            "",
            r.not_verified?.length ? r.not_verified.map((n: string) => `- ${n}`).join("\n") : "Nothing.",
            "",
            "### What a reviewer should look at first",
            "",
            r.first_look,
            ...(r.appendix_md ? ["", r.appendix_md] : []),
            "",
          ].join("\n")

          fs.mkdirSync(evidence, { recursive: true })
          fs.writeFileSync(path.join(evidence, "qa-report.md"), md)
          return { content: `Report accepted (${r.verdict}). Stop here; the pipeline publishes it.` }
        },
      })
    })
  },
})

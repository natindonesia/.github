import { Plugin } from "@opencode/plugin"
import fs from "node:fs"
import path from "node:path"

// What a reviewer can look at without downloading anything. A report that only
// cites text is a description of evidence, not evidence -- and the browser is
// in the run precisely so this is always possible.
const VISUAL = /\.(?:png|jpe?g|gif|webp|avif|svg|mp4|webm|mov)$/i

export default Plugin.define({
  id: "qa",
  async setup(ctx) {
    const evidence = path.resolve(String(ctx.options.evidenceDir ?? ""))
    const requireVisual = ctx.options.requireVisual !== false

    await ctx.tool.transform((editor) => {
      editor.add({
        name: "submit_report",
        description:
          "Submit the finished QA report. Call this once, as the last thing you do. " +
          "It is rejected -- and you should fix it and call again -- if a cited file does " +
          "not exist inside the evidence directory, if an issue cites nothing, or if " +
          (requireVisual ? "nothing cited is a screenshot or recording." : "a citation is outside the allowed evidence."),
        options: { codemode: false },
        input: {
          type: "object",
          properties: {
            issues: {
              type: "array",
              description:
                "One entry per verified finding. Empty when the system behaved as intended " +
                "or nothing worth reporting was found.",
              items: {
                type: "object",
                properties: {
                  intent: {
                    type: "string",
                    description:
                      "What the system or change is trying to achieve, inferred from the " +
                      "diff, manifests, issues or conversation.",
                  },
                  expected: {
                    type: "string",
                    description: "What should happen in the system, described concretely.",
                  },
                  actual: {
                    type: "string",
                    description:
                      "What actually happened, stated as observable facts without judgement.",
                  },
                  evidence: {
                    type: "array",
                    minItems: 1,
                    items: { type: "string" },
                    description:
                      "Paths relative to the evidence directory. At least one such path " +
                      "across the whole report must be a screenshot or recording when " +
                      "visual evidence is required.",
                  },
                },
                required: ["intent", "expected", "actual", "evidence"],
                additionalProperties: false,
              },
            },
          },
          required: ["issues"],
          additionalProperties: false,
        },
        execute: async (raw) => {
          const r = raw as any
          const issues = r.issues ?? []
          const bad: string[] = []

          for (const [i, issue] of issues.entries()) {
            if (!issue.evidence?.length) bad.push(`issue ${i + 1} cites no evidence`)
            for (const e of issue.evidence ?? []) {
              const p = path.resolve(evidence, e)
              if (!p.startsWith(evidence + path.sep)) bad.push(`issue ${i + 1}: ${e} is outside the evidence directory`)
              else if (!fs.existsSync(p)) bad.push(`issue ${i + 1}: ${e} does not exist`)
            }
          }
          const cited: string[] = issues.flatMap((issue: any) => issue.evidence ?? [])
          if (requireVisual && cited.length && !cited.some((e: string) => VISUAL.test(e))) {
            bad.push(
              "no screenshot or recording is cited: a report has to show what was seen, " +
                "not only describe it. Take one with browser_take_screenshot (or record a " +
                "flow with browser_start_video) and cite it.",
            )
          }

          if (bad.length) throw new Error("REJECTED, fix these and call again:\n- " + bad.join("\n- "))

          const verdict = issues.length ? "PASS WITH ISSUES" : "PASS"
          const md = [
            `## QA Report: ${verdict}`,
            "",
            ...(issues.length
              ? issues.flatMap((issue: any, i: number) => [
                  `### Issue ${i + 1}`,
                  "",
                  `**Intent:** ${issue.intent}`,
                  "",
                  `**Expected:** ${issue.expected}`,
                  "",
                  `**Actual:** ${issue.actual}`,
                  "",
                  "**Evidence:**",
                  "",
                  ...issue.evidence.flatMap((e: string, j: number) => [
                    `[${path.basename(e)}](${e})`,
                    ...(j < issue.evidence.length - 1 ? ["", "---", ""] : []),
                  ]),
                  "",
                ])
              : ["No issues found.", ""]),
          ].join("\n")

          fs.mkdirSync(evidence, { recursive: true })
          fs.writeFileSync(path.join(evidence, "qa-report.md"), md)
          return { content: `Report accepted (${verdict}). Stop here; the pipeline publishes it.` }
        },
      })
    })
  },
})

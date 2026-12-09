import { z } from "zod";

export const AssessmentSchema = z.strictObject({
  verdict: z.enum(["ready", "conditional", "blocked"]),
  checked_at: z.iso.datetime({ offset: true }),
  items: z.array(
    z.strictObject({
      id: z.string(),
      level: z.enum(["hard", "soft"]),
      ok: z.boolean(),
      detail: z.string(),
      fix: z.string().optional(),
    }),
  ),
});

export type Assessment = z.infer<typeof AssessmentSchema>;

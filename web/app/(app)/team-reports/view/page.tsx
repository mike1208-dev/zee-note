"use client";

import { Suspense } from "react";
import { ReportView } from "@/components/ReportView";

// /team-reports/view?id=42: a report of a team you manage, read-only. Its own page, so the owner, who writes no reports
// and has no My reports, can open it too
export default function TeamReportPage() {
  return (
    <Suspense>
      <ReportView team />
    </Suspense>
  );
}

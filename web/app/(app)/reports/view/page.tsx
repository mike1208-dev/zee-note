"use client";

import { Suspense } from "react";
import { ReportView } from "@/components/ReportView";

// /reports/view?id=42: one of your own reports
export default function ReportPage() {
  return (
    <Suspense>
      <ReportView />
    </Suspense>
  );
}

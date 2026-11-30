import type { Metadata } from "next";
import { Suspense } from "react";

import { Loading, PageBody } from "@/components/app/bits";
import { TimelineView } from "@/components/app/timeline";

export const metadata: Metadata = { title: "Timeline" };

export default function Page() {
  return (
    <PageBody className="max-w-6xl">
      <Suspense fallback={<Loading />}>
        <TimelineView />
      </Suspense>
    </PageBody>
  );
}

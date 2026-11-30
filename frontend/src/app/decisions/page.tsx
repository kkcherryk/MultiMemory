import type { Metadata } from "next";

import { PageBody } from "@/components/app/bits";
import { Decisions } from "@/components/app/decisions";

export const metadata: Metadata = { title: "Decisions" };

export default function Page() {
  return (
    <PageBody>
      <Decisions />
    </PageBody>
  );
}

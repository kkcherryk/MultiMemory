import type { Metadata } from "next";

import { PageBody } from "@/components/app/bits";
import { Conflicts } from "@/components/app/conflicts";

export const metadata: Metadata = { title: "Conflicts" };

export default function Page() {
  return (
    <PageBody>
      <Conflicts />
    </PageBody>
  );
}

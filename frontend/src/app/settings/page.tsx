import type { Metadata } from "next";

import { PageBody } from "@/components/app/bits";
import { Settings } from "@/components/app/settings";

export const metadata: Metadata = { title: "Settings" };

export default function Page() {
  return (
    <PageBody>
      <Settings />
    </PageBody>
  );
}

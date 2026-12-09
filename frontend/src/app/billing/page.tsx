import type { Metadata } from "next";

import { PageBody } from "@/components/app/bits";
import { Billing } from "@/components/app/billing";

export const metadata: Metadata = { title: "Billing" };

export default function Page() {
  return (
    <PageBody>
      <Billing />
    </PageBody>
  );
}

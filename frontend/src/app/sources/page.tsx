import type { Metadata } from "next";

import { PageBody } from "@/components/app/bits";
import { Sources } from "@/components/app/sources";

export const metadata: Metadata = { title: "Sources" };

export default function Page() {
  return (
    <PageBody>
      <Sources />
    </PageBody>
  );
}

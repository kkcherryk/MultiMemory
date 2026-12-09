import type { Metadata } from "next";
import { Suspense } from "react";

import { PageBody } from "@/components/app/bits";
import { LoginForm } from "@/components/app/login";

export const metadata: Metadata = { title: "Log in" };

export default function Page() {
  return (
    <PageBody className="flex justify-center md:pt-16">
      <Suspense>
        <LoginForm />
      </Suspense>
    </PageBody>
  );
}

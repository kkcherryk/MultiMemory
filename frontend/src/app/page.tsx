import { Suspense } from "react";

import { SystemStatus } from "@/components/system-status";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export default function Home() {
  return (
    <main className="mx-auto flex min-h-screen max-w-lg flex-col justify-center gap-8 px-4 py-16">
      <header>
        <h1 className="text-4xl font-semibold tracking-tight">MultiMemory</h1>
        <p className="mt-2 text-lg text-muted-foreground">Many sources, one current truth.</p>
      </header>
      <Card>
        <CardHeader>
          <CardTitle>System status</CardTitle>
        </CardHeader>
        <CardContent>
          <Suspense fallback={<p className="text-muted-foreground">Checking services...</p>}>
            <SystemStatus />
          </Suspense>
        </CardContent>
      </Card>
    </main>
  );
}

/** The layout route for `/libraries`: the list and each library's detail render inside it. */
import { createFileRoute, Outlet } from "@tanstack/react-router";

export const Route = createFileRoute("/libraries")({
  component: LibrariesLayout,
});

function LibrariesLayout() {
  return <Outlet />;
}

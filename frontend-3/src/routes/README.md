# Routes

This app uses **TanStack Start** file-based routing (TanStack Router). It is not Next.js or Remix:
there is no `app/` or `pages/` directory, no `page.tsx`/`layout.tsx`, no `loader` exports in the
Remix sense, and no `getServerSideProps`.

## Conventions

- Every file here is one route and exports `Route = createFileRoute("<path>")({ ... })`.
- `__root.tsx` is the only root layout. It holds the app shell, providers and the 404 page.
- `routeTree.gen.ts` (in `src/`) is **generated** from this folder. Never edit it by hand.

This project names routes with **flat dotted file names**, not folders:

| File | URL |
| --- | --- |
| `index.tsx` | `/` |
| `agents.index.tsx` | `/agents/` |
| `agents.$id.tsx` | `/agents/:id` |
| `workflows.$workflowName.edit.tsx` | `/workflows/:workflowName/edit` |
| `libraries.tsx` + `libraries.index.tsx` | a layout with an `<Outlet />`, and its index |

- `$name` is a path parameter, read with `Route.useParams()`.
- `.index` is the index route of a segment. Its path string ends in a slash (`"/agents/"`).
- A trailing underscore stops nesting under a parent layout: `admin.audit_.$eventId.tsx` is
  `/admin/audit/:eventId`, but it does **not** render inside `admin.audit.tsx`. The same applies to
  `ontology_.libraries.$libraryId.tsx`.
- Search params are typed with `validateSearch` and read with `Route.useSearch()`.
- Link with typed routes and params (`<Link to="/agents/$id" params={{ id }} />`), not built strings,
  so a renamed route fails the type check.

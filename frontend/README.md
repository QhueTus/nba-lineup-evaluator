# Frontend

This project was generated using [Angular CLI](https://github.com/angular/angular-cli) version 21.2.24.

## Development server

To start a local development server, run:

```bash
ng serve
```

Once the server is running, open your browser and navigate to `http://localhost:4200/`. The application will automatically reload whenever you modify any of the source files.

## Code scaffolding

Angular CLI includes powerful code scaffolding tools. To generate a new component, run:

```bash
ng generate component component-name
```

For a complete list of available schematics (such as `components`, `directives`, or `pipes`), run:

```bash
ng generate --help
```

## Building

To build the project run:

```bash
ng build
```

This will compile your project and store the build artifacts in the `dist/` directory. By default, the production build optimizes your application for performance and speed.

## Deployment configuration

On Vercel, the API shares the frontend's domain, so no frontend variables are needed. The settings below are for Railway or other split-domain deployments.

The frontend reads `BACKEND_PUBLIC_DOMAIN` at runtime through `server.js`. Set it on the frontend service to the backend's public origin, without an `/api/v1` suffix (for example, `https://your-backend.example.com`). The frontend does not need to be rebuilt when this value changes.

Set these on the backend service:

- `DATABASE_URL`
- `DJANGO_SECRET_KEY`
- `ALLOWED_HOSTS` to the backend's public hostname(s)
- `CORS_ALLOWED_ORIGINS` to the frontend's public origin(s)

## Running unit tests

To execute unit tests with the [Vitest](https://vitest.dev/) test runner, use the following command:

```bash
ng test
```

## Running end-to-end tests

For end-to-end (e2e) testing, run:

```bash
ng e2e
```

Angular CLI does not come with an end-to-end testing framework by default. You can choose one that suits your needs.

## Additional Resources

For more information on using the Angular CLI, including detailed command references, visit the [Angular CLI Overview and Command Reference](https://angular.dev/tools/cli) page.

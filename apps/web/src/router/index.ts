import { createRouter, createWebHistory } from "vue-router";
import App from "../App.vue";
import ResourceListView from "../views/ResourceListView.vue";
import ResourceDetailView from "../views/ResourceDetailView.vue";
import RegisterView from "../views/RegisterView.vue";
import VersionsView from "../views/VersionsView.vue";
import ReviewsView from "../views/ReviewsView.vue";
import DependenciesView from "../views/DependenciesView.vue";
import DiscoveryView from "../views/DiscoveryView.vue";
import CapabilityFinderView from "../views/CapabilityFinderView.vue";
import RegistrationDraftView from "../views/RegistrationDraftView.vue";
import JobsView from "../views/JobsView.vue";
import AuditLogView from "../views/AuditLogView.vue";
import WorkflowRunsView from "../views/WorkflowRunsView.vue";
import WorkflowTemplatesView from "../views/WorkflowTemplatesView.vue";
import ProjectsView from "../views/ProjectsView.vue";
import StandardFlowView from "../views/StandardFlowView.vue";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", component: ResourceListView },
    // Capability discovery: three-column console (filters | results | explanation).
    { path: "/discovery", component: DiscoveryView },
    // Ask for a capability in natural language; answers carry their evidence, and
    // a refusal is shown with the candidates that were considered.
    { path: "/find", component: CapabilityFinderView },
    { path: "/resources", component: ResourceListView },
    { path: "/resources/:id", component: ResourceDetailView, props: true },
    { path: "/register", component: RegisterView },
    // Draft a manifest from a description. Writes nothing; a human submits after.
    { path: "/register/draft", component: RegistrationDraftView },
    { path: "/resources/:id/versions", component: VersionsView, props: true },
    { path: "/resources/:id/reviews", component: ReviewsView, props: true },
    { path: "/resources/:id/dependencies", component: DependenciesView, props: true },
    { path: "/jobs", component: JobsView },
    // Workflow runs and their reviews. A run's snapshot is what it pinned, not the
    // definition as it reads today, so the screen shows the snapshot.
    { path: "/standard-flow", component: StandardFlowView },
    { path: "/workflows", component: WorkflowTemplatesView },
    { path: "/projects", component: ProjectsView },
    { path: "/workflow-runs", component: WorkflowRunsView },
    // Governance history. The hash chain is checked client-side per page, so a
    // break is visible without trusting the server to volunteer it.
    { path: "/audit", component: AuditLogView },
  ],
});

void App;

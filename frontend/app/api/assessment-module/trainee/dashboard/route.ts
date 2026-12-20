import { requireBackendSessionUser } from '@/app/lib/assessment/backend-auth'
import { getTraineeAssessmentDashboard } from '@/app/lib/assessment/module-service'
import { handleAssessmentRouteError, withAssessmentRequestContext } from '@/app/lib/assessment/route-utils'
import { conditionalWorkspaceJson } from '@/app/lib/assessment/workspace-version'

export const runtime = 'nodejs'

export async function GET(request: Request) {
  return withAssessmentRequestContext(request, async () => {
    try {
      const sessionUser = await requireBackendSessionUser(request, ['trainee'])
      return await conditionalWorkspaceJson(request, sessionUser, () => getTraineeAssessmentDashboard(sessionUser))
    } catch (error) {
      return handleAssessmentRouteError(error)
    }
  })
}

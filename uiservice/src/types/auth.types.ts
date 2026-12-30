/** Access levels, matching the backend's Role enum. */
export type UserRole = 'employee' | 'manager' | 'hod' | 'hr' | 'executive';

/** The synthetic person currently being viewed as. */
export interface AuthUser {
  displayName: string;
  role: UserRole;
  employeeId: string;
  department: string;
  designation: string;
}

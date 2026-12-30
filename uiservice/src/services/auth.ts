import axios from 'axios';
import { env } from '../utils/env';
import type { AuthUser, UserRole } from '../types/auth.types';

/* No login in this POC. The user picks a synthetic person to "view as", and
   that person's employee number is sent as the bearer value. The backend
   applies the same access rules a signed-in person with that role would get. */

const STORAGE_KEY = 'wm-hr-view-as';

interface DemoPerson {
  employee_no: string;
  name: string;
  department: string;
  designation: string;
  role: UserRole;
}

let current: string | null = null;

/** Everyone the backend offers in the picker. */
export async function loadPeople(): Promise<AuthUser[]> {
  const { data } = await axios.get<{ data: DemoPerson[] }>(`${env.apiBaseUrl}/demo/people`, {
    timeout: 10_000,
  });
  return data.data.map((p) => ({
    displayName: p.name,
    role: p.role,
    employeeId: p.employee_no,
    department: p.department,
    designation: p.designation,
  }));
}

export function rememberedPerson(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setCurrentPerson(employeeId: string): void {
  current = employeeId;
  try {
    localStorage.setItem(STORAGE_KEY, employeeId);
  } catch {
    /* storage may be unavailable; the choice still applies until reload */
  }
}

/** Bearer value for API calls: the employee number being viewed as. */
export async function getValidToken(): Promise<string | null> {
  return current;
}

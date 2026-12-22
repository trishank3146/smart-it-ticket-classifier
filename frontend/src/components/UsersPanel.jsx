import { useEffect, useState } from 'react'
import { ROLES, api } from '../api'

// Admin only: change user roles (least privilege: promote only who needs more access)
export default function UsersPanel({ currentUser }) {
  const [users, setUsers] = useState([])
  const [message, setMessage] = useState('')

  const load = () => api.users().then(setUsers).catch((err) => setMessage(err.message))

  useEffect(() => {
    load()
  }, [])

  const changeRole = async (user, role) => {
    try {
      await api.changeRole(user.id, role)
      setMessage(`${user.email} is now ${role}`)
      load()
    } catch (err) {
      setMessage(err.message)
    }
  }

  return (
    <section className="card" aria-labelledby="users-title">
      <h2 id="users-title">Users and roles</h2>
      <p aria-live="polite" className="small">{message}</p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th scope="col">Name</th><th scope="col">Email</th><th scope="col">Role</th></tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.name}</td>
                <td>{u.email}</td>
                <td>
                  <select aria-label={`Role for ${u.email}`} value={u.role}
                          disabled={u.id === currentUser.id}
                          onChange={(e) => changeRole(u, e.target.value)}>
                    {ROLES.map((r) => <option key={r}>{r}</option>)}
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

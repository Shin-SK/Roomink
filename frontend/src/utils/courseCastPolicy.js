export function courseAllowsCast(course, castId) {
  const id = Number(castId)
  if (Array.isArray(course.excluded_cast_ids)) return !course.excluded_cast_ids.includes(id)
  return !course.target_cast_ids?.length || course.target_cast_ids.includes(id)
}

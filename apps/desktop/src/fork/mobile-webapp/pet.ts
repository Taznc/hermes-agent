/** Fork-owned — iOS bug 5: marks the floating pet so the phone-drawer rule in
 *  mobile-webapp.css can hide it while a sidebar drawer is open (the pet
 *  defaults to the lower-left corner, i.e. over the drawer's session list). */
export const forkFloatingPetProps = { 'data-fork-floating-pet': '' } as const

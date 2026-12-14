# Base Builder Extended (BBE) 18.3.8

These examples use Blender’s Material Preview. Select the parts you want to change first. For the ringed planet below, the selection contains the 252 panels of the globe. Its three rings stay separate.

## Surface Grid

Open **Shapes** and choose **Surface Grid**. Use **Entire surface** to work on the selected shell or **Paint area** to restrict the edit. Hold **Ctrl** while painting to remove parts from the selection. **Pin border** holds the boundary of a painted area in place.

Drag a grid point to pull the hull into shape. Press **X**, **Y** or **Z** to constrain the drag. Hold **Ctrl** to follow the surface normal. Use **Fewer** or **More** to change how many control points you see.

![A mint control grid follows a planet made from panels while the surrounding rings remain separate.](images/surface-grid.webp)

**Fill gaps** adjusts the fit of nearby parts. **Auto refine** can add panels where the surface needs more detail. Turn it off to keep the count fixed. Tight folds can still show seams. Check the preview and the part count before clicking **Done**.

## Shape Studio blanks

Arrange a few shapes to work out the silhouette. Select one blank for **Dimensions** and **Deform**. Shift-click other blanks to include them in a merge. Overlap the joins before using **Merge blanks** or **Merge & Sculpt**.

![A single-color rocket made from twelve blank shapes with the Shape Studio merge controls open.](images/shape-blanks.webp)

The rocket still uses zero game parts. When you finish sculpting, click **Return to BBE**, choose the part and target count, then click **Populate shell**.

## Curve Studio bends

Select a curve and adjust its bend and taper. Use **Bend start** to choose where the hook begins. Add an opposite strand to form a pair you can edit independently.

![A pair of curved red and blue strands beside Curve Studio’s bend controls.](images/curve-bend.webp)

## Sculpt a panel surface

In Surface Grid, choose **Sculpt** and select **Inflate**. Adjust the brush radius and brush over the panels. Hold **Ctrl** to reverse Inflate or **Shift** to smooth. Orbit with the middle mouse button to check the profile before you finish.

![The Inflate brush over the surface of the ringed planet.](images/surface-sculpt.webp)

## Edit a curve guide

Move a guide point to redirect the strand. A duplicate you reposition individually keeps its adjustment while following later changes to the curve. Use **Hide curves** in the top bar to inspect the build without guides.

![A curved guide and its control points running through the strand of spheres.](images/curve-points.webp)
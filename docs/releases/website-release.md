# BBE and NMScribe release checklist

For each stable release, prepare the website screenshots and short feature bullets alongside the GitHub notes. Use the real release build in Blender. Show each important change clearly and inspect the captures for private details. Keep the app-specific capture guidelines. Use the same approved files for the website and Discord.

1. In the app repository create `docs/releases/<version>/images/`. Put one to five full-size screenshots there. Use short, lowercase PNG, JPEG or WebP filenames. Avoid thumbnail and preview suffixes. Each still must fit 8 MiB and 18 megapixels, with 24 MiB total.
2. Create `docs/releases/<version>/gallery.json` alongside the images directory. Include one to six highlights. Give each feature a short heading and a concrete benefit. Keep the important points first. Use plain text. Keep installation instructions, compatibility details and fixes in the GitHub notes.
3. Review the images, their order and the public wording. Include `"publishWebsite": true` to authorize website publication for this version. Run the read-only release check before tagging. Include the file and all listed screenshots in the exact Git commit that will be tagged.
4. Publish the stable GitHub release as **Latest**, with its complete installer ZIP and release notes. Artemis checks the published tag, verifies the installer, and updates the website using the published assets. The local development checkout is never the source for a public post.
5. Verify the app page and homepage show the new version, download, bullets and original photos. Ask Artemis **Preview BBE announcement** or **Preview NMScribe announcement**. Confirm the expected photos are attached and no screenshots from older releases appear. Quinn can show the same copy and full-size website links.

## Example gallery

Replace the sample version, file and text with real release material.

```json
{
  "version": "18.3.8",
  "publishWebsite": true,
  "slides": [
    {
      "file": "surface-grid.webp",
      "title": "Surface Grid",
      "alt": "A mint grid of controls wraps around a globe built from panels in Blender."
    }
  ],
  "highlights": [
    {
      "title": "Surface Grid",
      "text": "Pull out part of a hull or brush over a whole surface. Use Auto Refine to add panels on tight bends."
    }
  ]
}
```

Use the numeric version without a leading v in the folder and JSON. The GitHub tag can have a leading v. The release tool adds the product name and version to the public image filenames. For example, an NMScribe file named `lettering.webp` in the 2.2.17 release would appear under `/project-media/nmscribe/nmscribe-2-2-17-lettering.webp`.

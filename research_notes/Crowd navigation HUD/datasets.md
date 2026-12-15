# Vantage crowd navigation: datasets, simulators and HRTF resources

Researched 2026-12-15 for Vantage, a head-worn device for blind users: Orbbec Gemini 335L RGB-D camera plus IMU, detecting people, obstacles, drop-offs and glass, with spatial cues rendered through 3D HRTF audio.

**How to read the license column**
- **[V]** means the license was verified this session on the official page or repository, or in a search snippet quoting it.
- **[U]** means the license was not verified this session. It comes from memory or a secondary source. Check it before relying on it.
- **Commercial?** gives a first read only, not legal advice. "Eval-only" means using the data internally to benchmark is arguably fine, but training a shipped model on it is not. Get legal review before training any shipped model on NC/ND or "academic use" data.
- **Use** names the main way Vantage would use the item: Train, Sim (simulation or replay), or Bench (benchmark/evaluation).

---

## 1. Crowd and pedestrian trajectory datasets, and crowd simulators

| Name | URL | Contents | License | Commercial? | Vantage use |
|---|---|---|---|---|---|
| **JRDB (JackRabbot Dataset and Benchmark)** | https://jrdb.erc.monash.edu/ (dataset page: /dataset/) | Robot-egocentric multimodal data recorded in crowded campus indoor and outdoor scenes: stereo RGB plus a 360° cylindrical camera, 2× 16-beam LiDAR, RGB-D (in JRDB 2019), IMU/odometry. 64 min, 54 sequences, more than 2.4M 2D boxes, 1.8M 3D boxes, tracks. Later versions add pose, social groups, actions and panoptic labels. | **CC BY-NC-SA 3.0** [V] | No (NC). Eval-only. | Bench: closest public match to "egocentric sensor rig walking through crowds". Use it to score person detection and 3D localisation, tracking, and time-to-collision (TTC) estimates. Replay the RGB-D/LiDAR sequences through the perception stack as a simulated walk. |
| **SiT (Social Interactive Trajectory)**, NeurIPS 2023 D&B | https://spalaboratory.github.io/SiT/ · https://github.com/SPALaboratory/SiT-Dataset | Robot moving through crowds indoors and outdoors: 2× 3D LiDAR, 5 cameras (360°), 2 IMUs, RTK. 2D and 3D boxes, IDs, semantic maps. Download requires a Google Form. | Not stated in the snippets seen. Form-gated. [U] | Assume no until the form or terms are read. | Bench: human-robot interactive trajectories recorded from a moving platform, so ego-motion compensation can be tested. |
| **THÖR** (Örebro) | http://thor.oru.se/thor.html · mirror: https://research.aalto.fi/en/datasets/th%C3%B6r-tracking-human-motion-at-%C3%B6rebro-university/ | Indoor mocap-accurate human trajectories (more than 600 individual and group trajectories), eye gaze, a robot with LiDAR, and helmet cameras on some participants. Small (GB scale). | **CC BY 4.0** [V] | **Yes** (attribution) | Sim and Train: realistic indoor crowd trajectories to drive simulated agents. Commercial-safe ground truth for training trajectory and TTC prediction. Note that THÖR-MAGNI, the follow-up, is a separate release with its own license [U]. |
| **Stanford Drone Dataset (SDD)** | https://cvgl.stanford.edu/projects/uav_data/ | Top-down drone video of 8 Stanford campus scenes. About 20k targets: pedestrians, cyclists, carts. About 70 GB. | **CC BY-NC-SA 3.0** [V] | No | Sim: trajectory priors for mixed pedestrian and bicycle outdoor scenes. Bench: trajectory prediction. |
| **ETH (BIWI Walking Pedestrians) / UCY (Zara, Univ, Students)** | ETH: https://icu.ee.ethz.ch/research/datsets.html · UCY: https://graphics.cs.ucy.ac.cy/research/downloads/crowd-data (both [U] as URLs) | Top-down video plus annotated 2D trajectories in 5 scenes. Tiny (MB). The de facto trajectory-prediction benchmark. | No explicit license on the pages [U]. Treat as research-only. | Unclear: eval-only | Sim: replay trajectories as crowd agents in 2D simulation. Bench: standard ADE/FDE comparison. |
| **TrajNet++** | https://www.aicrowd.com/challenges/trajnet-a-trajectory-forecasting-challenge · code: https://github.com/vita-epfl/trajnetplusplusbaselines | Curated, interaction-focused splits of ETH/UCY/WildTrack/L-CAS and others, plus synthetic ORCA data. Evaluation tools including collision metrics. | Code MIT [U]. Data inherits the licenses of its sources. | Code yes, data mixed | Bench: the collision-rate metric suits "will this person collide with the user". |
| **ATC pedestrian tracking dataset** (ATR, Osaka ATC shopping centre) | https://dil.atr.jp/crest2010_HRI/ATC_dataset/ [U] | Tracks from 3D range sensors in a roughly 900 m² shopping-centre atrium: position, height, facing direction. Collected over about 92 days, multi-GB. | "Free for research" [U] | Unclear: eval-only | Sim: dense, long-duration real crowd flows for stress-testing in shopping-centre conditions. Good for statistical crowd density distributions. |
| **Edinburgh Informatics Forum Pedestrian Database** | https://homepages.inf.ed.ac.uk/rbf/FORUMTRACKING/ [U] | Overhead-camera trajectories in a university atrium over months, about 92k trajectories. Small. | No explicit license [U] | Unclear: eval-only | Sim: indoor lobby crowd flow statistics such as entry points and speeds. |
| **CrowdNav** (Chen et al., SARL) | https://github.com/vita-epfl/CrowdNav | Gym-style 2D crowd simulator with ORCA and social-force humans, plus RL baselines (SARL, LSTM-RL, CADRL). | MIT [U] | Yes (if MIT) | Sim: fastest way to generate synthetic "user walking through N humans" episodes for alert-policy tuning (when to beep). |
| **CrowdNav++ / CrowdNav_Prediction_AttnGraph** (Liu et al.) | https://github.com/Shuijing725/CrowdNav_Prediction_AttnGraph [U] | CrowdNav extension with trajectory-prediction-aware attention graph and richer human behaviours. | MIT [U] | Yes (if MIT) | Sim: same use as CrowdNav, with predicted-trajectory inputs. |
| **RVO2 (ORCA)** | https://github.com/snape/rvo2 · https://gamma.cs.unc.edu/RVO2/ | C++ ORCA multi-agent collision-avoidance library. Python bindings exist (Python-RVO2). | **Apache-2.0** (code), CC BY-SA 4.0 (docs) [V] | **Yes** | Sim: crowd agent motion inside custom simulators or a Habitat/Isaac scene. |
| **pedsim_ros / libpedsim** (social force) | https://github.com/srl-freiburg/pedsim_ros | Helbing social-force crowd simulator: groups, activities, simulated point-cloud sensors, Gazebo hook. | **libpedsim: LGPL. ROS integration: BSD** [V] | Yes (LGPL: dynamic link) | Sim: ROS/Gazebo crowd scenes that emit simulated sensor data. |

## 2. Egocentric, wearable and indoor RGB-D datasets

| Name | URL | Contents | License | Commercial? | Vantage use |
|---|---|---|---|---|---|
| **OpenLORIS-Scene** | https://lifelong-robotic-vision.github.io/dataset/scene.html · terms: https://github.com/lifelong-robotic-vision/OpenLORIS-Scene/blob/master/download.md | Real-world robot sequences (office, corridor, home, cafe, market) with RealSense D435i RGB-D plus IMU, T265 fisheye plus IMU, wheel odometry, mocap or LiDAR ground truth. Dynamic people and changing lighting. Tens of GB. | **CC BY-ND 4.0** [V]. The terms page states that commercial use is allowed but derivative datasets may not be distributed. | **Yes** (internal use; do not redistribute modified data) | Bench and Sim: the best public match to "RGB-D + IMU in crowded scenes". Tests the VIO/SLAM, IMU-gravity floor estimation and drop-off logic on D435i data, which is similar to the Gemini 335L stereo-IR depth. |
| **TUM RGB-D** | https://cvg.cit.tum.de/data/datasets/rgbd-dataset | 39 Kinect v1 sequences, 30 Hz RGB-D, mocap ground-truth pose, Kinect accelerometer only (no gyro). Includes "walking" dynamic-person sequences. About 50 GB. | **CC BY 4.0** [V] | **Yes** | Bench: depth-pipeline, ego-motion and dynamic-object robustness on the fr3/walking_* sequences. Commercial-safe regression data. |
| **ETH3D SLAM** | https://www.eth3d.net/slam_datasets | Indoor and outdoor sequences. Mono, stereo, RGB-D and **IMU** zips per sequence, with ground truth. | **CC BY-NC-SA 4.0** [V] | No | Bench: RGB-D + IMU SLAM accuracy. |
| **Ego4D** | https://ego4d-data.org/ | About 3,670 h of head-mounted egocentric video. Some IMU, some stereo, gaze. Very large (TB). | Ego4D License Agreement (signed request) [U]. Treat as research-only until read. | Assume no | Train (research only): head-motion priors, egocentric person detection pretraining. Head-IMU patterns while walking help tune the IMU stabilisation filter. |
| **EgoBlind** (NeurIPS 2025) | https://github.com/doc-doc/EgoBlind · paper: https://arxiv.org/abs/2503.08221 | 1,392 egocentric videos recorded by blind users, plus 5,311 questions posed by blind users. RGB only. | Not seen [U] | Unknown | Bench: real blind-user egocentric viewpoint, gait and camera shake. Useful to test the perception stack on authentic head motion and to collect hazard scenarios. |
| **Multi-Modal Dataset for Urban Navigation by Blind Individuals** (Kim et al., UrbanAccess 2024) | https://accessiblecities.github.io/UrbanAccess2024/assets/papers/Kim_AMultimodalDatasetForUrbanNavigationByBlindIndividuals_UrbanAccess2024.pdf | Third-person video, egocentric video and motion data of blind pedestrians navigating city routes. | Not seen [U] | Unknown | Bench: blind gait and walking-speed priors. Shows where existing aids fail. |
| **"EgoPed", "VIDD"** | — | Could not confirm these names as public datasets. They may be misremembered. | — | — | Use EgoBlind and the Kim et al. dataset instead. |
| **NYU Depth V2** | https://cs.nyu.edu/~fergus/datasets/nyu_depth_v2.html [U] | 1,449 densely labelled RGB-D frames plus 407k raw Kinect frames from 464 indoor scenes, with accelerometer. About 2.8 GB labelled, 428 GB raw. | No explicit license [U] | Unclear: eval-only | Train/Bench (research): indoor depth and segmentation, floor-plane and obstacle segmentation baselines. |
| **SUN RGB-D** | https://rgbd.cs.princeton.edu/ | 10,335 RGB-D images from 4 sensors, including NYU, B3DO and SUN3D. 2D and 3D boxes, segmentation. | No explicit license [U] | Unclear: eval-only | Bench: 3D obstacle detection across different depth sensors, which helps test domain shift to the Gemini 335L. |
| **ScanNet / ScanNet++** | http://www.scan-net.org/ · https://kaldir.vc.in.tum.de/scannetpp/ | 1,513 indoor RGB-D scans, 2.5M frames, meshes, semantics (ScanNet++ adds DSLR, laser scans and iPhone data). | ScanNet Terms of Use: non-commercial research [U] | No | Sim: render Gemini-like depth along synthetic walking paths. Train for research only. |
| **Matterport3D** | https://niessner.github.io/Matterport/ | 90 building-scale RGB-D panorama scans, 10.8k panoramas, meshes, semantics. | Matterport academic Terms of Use, non-commercial [U] | No | Sim: Habitat scenes for indoor walking with stairs and drop-offs. |
| **HM3D / HM3D-Semantics** | https://aihabitat.org/datasets/hm3d/ · https://github.com/facebookresearch/habitat-matterport3d-dataset | 1,000 building-scale textured meshes, 112.5k m² navigable space. Semantics for a subset. | Matterport: "academic, non-commercial purposes only" [V] | **No** | Sim: the largest source of synthetic-depth walk-throughs in Habitat. Use for research and prototyping only. |
| **Replica** | https://github.com/facebookresearch/Replica-Dataset | 18 photoreal indoor reconstructions with HDR textures, semantics, glass and mirror surfaces. | Replica research license, non-commercial [U] | No | Sim: high-fidelity depth rendering, including mirror and glass reflectors, to test glass handling. |
| **Habitat-Sim / Habitat-Lab** | https://github.com/facebookresearch/habitat-sim | Fast photoreal simulator. Configurable RGB-D sensor (set intrinsics to the Gemini 335L), depth noise models, agent motion. | MIT [U] | **Yes** (code). Scene datasets carry their own licenses. | Sim: render synthetic Gemini-style RGB-D plus pose along head-height (about 1.6 m) walking paths. Inject a noise model to match stereo-IR depth. |

## 3. Hazard-specific datasets: drop-offs, stairs, curbs, glass and sidewalk obstacles

| Name | URL | Contents | License | Commercial? | Vantage use |
|---|---|---|---|---|---|
| **ROD (Real-time Obstacle Detection) dataset** (already in use) | https://www.kaggle.com/datasets/abtinzandi/obstacle-detection-dataset | Smartphone-view obstacle images for assistive vision. | Check the Kaggle license field [U] | Check | Train: current obstacle detector baseline. |
| **OD: Obstacles on blind sidewalk** (Tang et al. 2021) | https://www.researchgate.net/publication/353939298_A_dataset_for_the_recognition_of_obstacles_on_blind_sidewalk | Outdoor obstacles on Chinese tactile-paving sidewalks: bikes, cones, poles and similar. | Not stated [U] | Unknown | Train/Bench: sidewalk obstacle classes. |
| **Obstacles Avoidance Assistance for Visually Impaired** (Mendeley) | https://data.mendeley.com/datasets/xwhnp82rhk | Annotated images in 4 classes (pole, fence, bump, hole) across varied lighting. Built from Roboflow sources. | Mendeley Data, usually CC BY 4.0, but check the page [U] | Likely yes; check | Train: includes **hole** (a drop-off) and bump classes. |
| **PEDESTRIAN** (Christou et al.) | (see emergentmind summary; source URL to confirm) [U] | Large egocentric video of urban sidewalk obstacles from a pedestrian's point of view. | [U] | Unknown | Train/Bench: egocentric sidewalk obstacles. |
| **Roboflow Universe: Sidewalk Barriers, stairs and curb sets** | https://universe.roboflow.com/sidewalk-barriers-datasets/sidewalk-barriers | About 24k images: curb, stairs, person, bike, pedestrian lane and similar. Many smaller stair and curb projects exist. | License per project, often CC BY 4.0 [U] | Check each project | Train: curb and stair detection in RGB. Pair with geometric drop-off detection from depth plus IMU gravity, which should remain the primary drop-off detector. |
| **Trans10K / Trans10K-v2** | https://xieenze.github.io/projects/TransLAB/TransLAB.html | 10,428 images of transparent things and stuff. v2 has 11 fine-grained classes including glass wall, glass door and window. | No license seen on project page [U]. Research use. | Unclear: eval-only | Train/Bench: glass wall and door segmentation in RGB, which complements depth holes and invalid pixels on glass. |
| **GDD (Glass Detection Dataset)** (Mei et al., CVPR 2020) | https://mhaiyang.github.io/CVPR2020_GDNet/ [U] | 3,916 images with glass masks. | Research only [U] | Unclear: eval-only | Bench: glass detection. |
| **RGB-D glass segmentation datasets** (e.g. Lin et al., AAAI 2025 RGB-D glass, "RGBD-GSD") | https://ojs.aaai.org/index.php/AAAI/article/view/32558 | RGB-D pairs with glass masks. The most relevant setup for Vantage, because it learns from depth failure patterns. | [U] | Unknown | Train/Bench: RGB-D fusion glass detector. |
| **Mirror datasets: MSD (Yang et al. ICCV 2019), PMD (Lin et al. CVPR 2020)** | [U] (project pages from the authors) | About 4k and 6k images with mirror masks. | Research only [U] | Unclear | Bench: mirror false positives (people reflected in mirrors). |
| **Mapillary Vistas v2** | https://www.mapillary.com/dataset/vistas | 25k high-res street-level images. 124 semantic and 70 instance classes, including curb, curb cut, sidewalk, pothole, manhole, pole, bike rack and crosswalk. | **CC BY-NC-SA 4.0** for the research edition [V]. Mapillary/Meta has offered commercial licensing [U]. | No (unless commercially licensed) | Train (research): sidewalk, curb and curb-cut segmentation for outdoor scenes. |
| **Cityscapes** | https://www.cityscapes-dataset.com/ | 5k fine and 20k coarse labelled urban frames, stereo plus disparity. | Custom: non-commercial [U] | No | Bench: outdoor semantics, sidewalk and person. Car-mounted viewpoint, so the domain gap to a head-worn camera is large. |
| **Wet floor / low obstacles** | — | No strong public wet-floor dataset found. Low obstacles appear in Lost & Found (car-view) and some Roboflow sets [U]. | — | — | Collect in-house with the Gemini 335L. Glossy wet floors mainly show up as depth holes or specular IR. |

## 4. HRTF datasets (SOFA format) and transfer measurements for head-worn audio

Central index: SOFA "Files" page (https://www.sofaconventions.org/mediawiki/index.php/Files) and the SONICOM Ecosystem (https://ecosystem.sonicom.eu/databases), which now hosts the SOFA repository. The sofacoustics.org/data mirror is still online. Note that ecosystem.sonicom.eu could not be fetched from this session (network allowlist), but it was readable through the Firecrawl scrape.

| Name | URL | Contents | License | Commercial? | Vantage use |
|---|---|---|---|---|---|
| **SADIE II** (York) | https://www.york.ac.uk/sadie-project/database.html · Zenodo: https://zenodo.org/records/10886409 (4.3 GB) | 18 human subjects (H3–H20) plus 2 dummy heads (KU100 D1, KEMAR D2). HRIR SOFA at 44.1/48/96 kHz, 3D head scans. | **Apache-2.0** [V] | **Yes** | Default HRTF set. Ship the KU100 or KEMAR set as the generic HRTF. Use subjects for A/B selection ("pick the HRTF that sounds most outside your head"). |
| **ARI HRTF database** (Austrian Academy of Sciences) | https://www.oeaw.ac.at/isf/hrtf · SONICOM DB 14/16/18/19 | More than 250 listeners, in-the-ear HRTFs and DTFs (1,550 directions). Behind-the-ear (BTE) sets and artificial heads also available. | **CC BY-SA 4.0** [V] (SONICOM rights field) | Yes, but ShareAlike applies to redistributed HRTF data. Embedding modified SOFA files in firmware may trigger ShareAlike for those files only. Get legal review. | Large pool for HRTF personalisation and selection research. ARI BTE is relevant if the device ever uses BTE mics. |
| **HUTUBS** (TU Berlin) | https://dx.doi.org/10.14279/depositonce-8487 | 96 subjects: measured and simulated HRIRs, 3D head meshes, anthropometrics, headphone IRs. | Likely CC BY 4.0 (DepositOnce) [U] | Likely yes | Personalisation: anthropometry-to-HRTF mapping, so an HRTF can be chosen from head size or photos. |
| **MIT KEMAR** (Gardner & Martin 1994) | http://sound.media.mit.edu/resources/KEMAR.html · SOFA: SONICOM DB 84 | KEMAR dummy head, 710 directions, 44.1 kHz. | Free use with citation, "no restrictions" [U] | Likely yes | Baseline generic HRTF for early prototyping and regression tests. |
| **CIPIC** (UC Davis) | https://www.ece.ucdavis.edu/cipic/spatial-sound/hrtf-data/ · SONICOM DB 72 | 45 subjects, 1,250 directions, anthropometrics. | Freely available, wording unverified [U] | Likely yes | Personalisation via anthropometry. A classic baseline. |
| **IRCAM LISTEN** (and BiLi, CROSSMOD) | http://recherche.ircam.fr/equipes/salles/listen/ · downloads: http://opendap.ircam.fr/download/ | 50 subjects (LISTEN), 56 (BiLi), 24 (CROSSMOD). HRTF/DTF, multiple sample rates. | [U] | Unknown | Extra subjects for selection studies. |
| **3D3A Lab** (Princeton) | https://3d3a.princeton.edu/3d3a-lab-head-related-transfer-function-database | 38 subjects (in-ear HRTF SOFA), 31 head and torso scans, mannequins. | "Freely available" [U] | Unknown | Personalisation from 3D scans. |
| **TH Köln head-gear HRTFs** (KU100 and HMS II wearing head gear) | https://zenodo.org/record/3928465 | High-resolution HRTFs measured **while the dummy head wears head gear** such as HMDs. | Zenodo, typically CC BY 4.0 [U] | Likely yes | Very relevant: shows how a head-worn device frame changes HRTF cues. Use to judge whether Vantage's housing degrades localisation. |
| **TH Köln near-field KU100** | https://zenodo.org/record/4297951 | KU100 HRTFs at several near distances. | [U] | Likely yes | Near-field rendering for obstacles under 1 m. |
| **Hearpiece / OlHeaD** (Oldenburg) | https://zenodo.org/records/4280526 · https://uol.de/mediphysik/downloads/hearingdevicehrtfs | Transfer functions at hearing-device and earpiece mic and driver positions, open and occluded ear, 25 humans plus KEMAR. | [U] | Likely yes (Zenodo) | Relevant if Vantage uses open-ear or in-ear transducers: shows how cues change at device mic and driver positions. |
| **Meta Sound Sphere 2 (SS2)** | https://facebookresearch.github.io/SS2_HRTF/ | 78 listeners plus repeat measurements, and KEMAR, HATS and KU100. | [U] | Unknown | Large, modern, high-resolution set. |
| **Bone-conduction HRTFs** | — | **No public bone-conduction HRTF SOFA dataset found.** Literature only, e.g. Wersényi 2023, "comparison of transfer functions of open ear canal headsets" (https://dael.euracoustics.org/confs/fa2023/data/articles/000014.pdf). | — | — | Plan in-house measurement: KEMAR or HATS with an artificial mastoid or skull simulator (e.g. B&K 4930), measure the device's bone-conduction transducer response, and build an EQ that sits in front of a standard air-conduction HRTF. Validate localisation with users, because bone conduction keeps poor elevation cues. |

## 5. Simulators and RGB-D replay (no hardware needed)

| Name | URL | What it gives | License | Commercial? | Vantage use |
|---|---|---|---|---|---|
| **Habitat-Sim** | https://github.com/facebookresearch/habitat-sim | Photoreal RGB-D at thousands of FPS. Custom sensor intrinsics and noise. Can add humanoid avatars (Habitat 3.0). | MIT [U] | Yes (scene data separately licensed) | Synthetic walking-path RGB-D for drop-off, stair and obstacle tests. Use ReplicaCAD (CC BY 4.0 [U]) for commercial-safe scenes. |
| **CARLA** | https://carla.org · https://github.com/carla-simulator/carla | Urban simulator with walkers (AI controller), RGB, depth, semantic and IMU sensors. | Code MIT, assets CC BY [U] | Yes | Sim: outdoor crosswalks, curbs and crowds of walkers. Attach a sensor at head height to a walker. |
| **NVIDIA Isaac Sim** | https://developer.nvidia.com/isaac/sim · https://github.com/isaac-sim/IsaacSim | RTX ray-traced RGB-D (handles glass refraction better), IMU, people simulation (omni.anim.people). | Open-sourced 2025 under Apache-2.0, some components under the NVIDIA license [U] | Mostly yes; check components | Sim: physically based glass and mirror depth artefacts. Crowds with animated people. |
| **Gazebo (Harmonic) + crowd plugins** | https://gazebosim.org · pedsim_ros (above) · e.g. gazebo actors / "gazebo_sfm_plugin" [U] | Physics plus RGB-D/IMU sensors. Crowds via actors with social-force plugins. | Apache-2.0 [U] | Yes | Sim: ROS 2 pipeline tests with simulated crowds. |
| **PedSim (pedsim_ros)** | https://github.com/srl-freiburg/pedsim_ros | See section 1. | LGPL (core) / BSD (ROS) [V] | Yes | Crowd agent driver. |
| **CrowdNav / CrowdNav++** | see section 1 | Light 2D Gym simulation. | MIT [U] | Yes | Alert-policy tuning. |
| **Orbbec SDK v2 record/playback (pyorbbecsdk)** | https://github.com/orbbec/pyorbbecsdk (branch v2-main) · API: https://orbbec.github.io/pyorbbecsdk/source/6_API_Reference/record_playback.html · guide: https://orbbec.github.io/pyorbbecsdk/source/5_Application_Guide/ApplicationGuide.html | Records all enabled device streams to a **`.bag`** file and replays them through the normal `Pipeline` API. | pyorbbecsdk Apache-2.0 [U] | Yes | **Primary tool for real-data regression:** record Gemini 335L walks once, then replay them through the perception and audio stack in CI. |

### Orbbec `.bag` record and playback: confirmed details [V, from the official pyorbbecsdk docs and examples]

- The format is a **`.bag` file** produced by the SDK's `RecordDevice`. The examples README says "Record all streams to `.bag`". Whether the container can be read by standard ROS `rosbag` tools was not verified, so treat it as **SDK-readable only** until tested. Convert to PNG/NPY with `examples/advanced/03_save_image_to_disk.py`-style code if other tools need the frames.
- Example scripts (v2-main): `examples/advanced/01_recorder.py` (GUI preview or `--no-gui` headless, pause and resume) and `examples/advanced/02_playback.py` (replays `.bag` with auto-loop and a multi-stream grid).
- Recording pattern:
  ```python
  from pyorbbecsdk import *
  pipeline = Pipeline(); device = pipeline.get_device()
  config = Config()
  # enable desired streams (color, depth, IR, accel, gyro) on config, then pipeline.start(config)
  recorder = RecordDevice(device, "walk_001.bag")
  recorder.resume()   # start/resume writing
  ...
  recorder.pause()    # pause; delete/let go of recorder to close file
  ```
- Playback pattern:
  ```python
  playback = PlaybackDevice("walk_001.bag")
  pipeline = Pipeline(playback)
  config = Config()   # enable stream types found in playback.get_sensor_list()
  playback.set_playback_status_change_callback(cb)  # PlaybackStatus.STOPPED -> loop
  pipeline.start(config)
  frames = pipeline.wait_for_frames(100)
  ```
- Caveats:
  - Confirm that the IMU streams (accel and gyro) of the Gemini 335L are actually captured in the bag on your firmware and SDK version. The docs' example loops only enable "video sensors", so enable accel and gyro explicitly.
  - Playback runs at recorded real-time by default. Frame-indexed random access has been a requested feature (pyorbbecsdk issue #62). Check `PlaybackDevice` for seek and rate methods in your version [U].
  - Save the device calibration (intrinsics and extrinsics) alongside each bag, plus a JSON sidecar with depth preset, laser and exposure settings.

---

## Top 8 to use first

1. **Orbbec SDK v2 `.bag` record/playback (pyorbbecsdk)** (Apache-2.0 [U], commercial-safe). Real Gemini 335L data with real IMU is irreplaceable. Build a regression library of walks (crowds, stairs, curbs, glass doors) and replay it in CI. This is the ground truth for everything else.
2. **SADIE II HRTFs** (Apache-2.0 [V], commercial-safe). A clean permissive license, SOFA, dummy and human heads. Ship KU100 or KEMAR as the default HRTF and offer human sets for selection.
3. **OpenLORIS-Scene** (CC BY-ND 4.0 [V], commercial use allowed but no redistribution of derivatives). The only public RGB-D + IMU set with real people moving through offices, markets and cafes. Use it to benchmark VIO, gravity and floor estimation and person detection on a D435i-class stereo depth camera.
4. **JRDB** (CC BY-NC-SA 3.0 [V], **non-commercial: evaluation only**). The best egocentric crowd perception benchmark (360° camera, LiDAR, 3D person tracks). Use it to score detection, tracking and TTC, but do not train shipped models on it.
5. **THÖR** (CC BY 4.0 [V], commercial-safe). Accurate indoor human trajectories and group behaviour. Drive simulated crowds and train or validate trajectory and TTC prediction without license risk.
6. **RVO2/ORCA + CrowdNav (+ pedsim_ros)** (Apache-2.0 [V] / MIT [U] / LGPL+BSD [V], commercial-safe). Cheap, scalable synthetic crowd episodes for tuning alert timing, false-alarm rate and the audio-cue policy. Seed agent speeds and densities from THÖR, ATC and ETH/UCY statistics.
7. **Habitat-Sim (+ ReplicaCAD for commercial-safe scenes; HM3D/Replica for research)** (MIT code [U]; HM3D is non-commercial [V]). Render synthetic Gemini-like depth along head-height paths with stairs, drop-offs and glass to stress-test geometric drop-off detection before field collection.
8. **TUM RGB-D (fr3/walking_*)** (CC BY 4.0 [V], commercial-safe). A standard, permissively licensed RGB-D benchmark with dynamic people, for depth-pipeline and ego-motion regression. Pair it with **Trans10K-v2 / RGB-D glass datasets** for the glass head (research-only [U]). Collect an in-house Gemini 335L glass set early, because no commercial-safe glass dataset was found.

### Commercial-safety summary
- **Safe for commercial training and use (license verified):**
  - SADIE II (Apache-2.0)
  - THÖR (CC BY 4.0)
  - TUM RGB-D (CC BY 4.0)
  - OpenLORIS-Scene (CC BY-ND 4.0: use allowed, no redistribution of derivatives)
  - ARI HRTF (CC BY-SA 4.0, with a ShareAlike caveat)
  - RVO2 (Apache-2.0)
  - pedsim_ros (BSD) with libpedsim (LGPL)
- **Likely safe, license not verified this session:**
  - Code: Habitat-Sim (MIT), CrowdNav (MIT), CARLA (MIT/CC BY), Gazebo (Apache-2.0), pyorbbecsdk (Apache-2.0)
  - HRTF data: HUTUBS (CC BY 4.0?), MIT KEMAR, CIPIC, TH Köln Zenodo sets
- **Non-commercial: evaluation or research only:**
  - JRDB, Stanford Drone, ETH3D (CC BY-NC-SA)
  - HM3D, Matterport3D, ScanNet, Replica (academic terms)
  - Mapillary Vistas research edition (CC BY-NC-SA), Cityscapes
  - Likely Ego4D
- **Unclear (no explicit license; assume research-only):** ETH/UCY, ATC, Edinburgh Forum, NYU Depth V2, SUN RGB-D, Trans10K, GDD, mirror datasets, EgoBlind, SiT, ROD (check Kaggle), OD (blind sidewalk).
- **Gaps to fill in-house:**
  - Bone-conduction transfer functions
  - Wet-floor and glass-door RGB-D from the Gemini 335L
  - Head-height drop-off and stair-descent RGB-D + IMU sequences

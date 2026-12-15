;;;
;;; example dummy agent
;;;  

(clear-all)

;;; in the agent, arbitrary helper functions may be defined
;;; using Common Lisp, but also all add-ons of the SBCL lisp
;;; system, in particular loading shared libraries and calling
;;; functions in those libraries.
;;; For details, see SBCL manual regarding its alien function interace
;;; or have a look into gameserver/geomates.lisp which connects to a C library
;;;
;;; Additionally, you can use run-program to call any external software.
;;; Note that the process will be run in a null environment by default, so
;;; all pathnames must be explicit. To handle different locations, a simple
;;; "or" may be all it takes:

(defparameter *my-ls* (or (probe-file "/bin/ls")
			  (probe-file "/usr/bin/ls")
			  (probe-file "some/path"))
  "binds to the first file that exists")

(defun count-entries ()
  "counts the number of files/directories in the root directory"
  (count #\Newline ; just count linebreaks since after printing a name, ls prints a newline
	 (with-output-to-string (result) ; temporary string output stream
	   (run-program (probe-file "/bin/ls") (list "/") :output result))))
      
;;; In case you need to differentiate different environments/OS/compilers:
;;; have a look at Common-Lisps reader macros #+/#- (like #ifdef in C),
;;; which refer to the global variable *features*
;;; examples:
;;; #+SBCL (print "I'm running the SBCL compiler")
;;; (defparameter *magic-code* #+LITTLE-ENDIAN #x0f12 #-LITTLE-ENDIAN 0x120f)


;;;
;;; Now comes the core Act-R agent
;;;

(define-model lost-agent

  ;; ACT-R parameters to choose production rules randomly if more than one is matched 
  (sgp :egs 0.2)
  (sgp :ans nil :lf 0.2)
  (sgp :esc t)
  (sgp :do-not-harvest  imaginal) ;;do not clear imaginal buffer when not used on RHS
  (sgp :key-closure-time 0.1) ;; define how long a key is pressed (in seconds), default is 0.1 seconds

  ;; [find explanation in actr7.x/examples/vision-module]
  (chunk-type (polygon-feature (:include visual-location)) regular)
  (chunk-type (polygon (:include visual-object)) sides)
  
  
  ;; [see definition in vision module]
  ;;(chunk-type (oval (:include visual-object)) (oval t))
  
  ;; [might be obsolete] Do this to avoid the warnings when the chunks are created
  (define-chunks true false polygon)
  
  ;; [might be obsolete] stuff the leftmost item
  (set-visloc-default screen-x lowest)

  (chunk-type goal state nextstep)
  (chunk-type working_memory player_type)
  (chunk-type control intention key)

  (add-dm
   (rect) (disc) (none)
   (w) (a) (s) (d) (move-up) (move-down) (move-left) (move-right)
   (listen-for-server) (focus-on-server-message) (process-server-message)
   (server) (query-next-step) (map-to-key-press)
    (up-control   isa control intention move-up    key w)
   (down-control  isa control intention move-down  key s)
   (left-control  isa control intention move-left  key a)
   (right-control isa control intention move-right key d)
   (first-goal isa goal state listen-for-server)
   )

  (goal-focus first-goal)
  
  ;; First listen to server whether the agent is a disc or a rect
  ;; Requesting audio-location not strictly necessary, if buffer stuffing is enabled (default)
  (p listen-to-server
    =goal>
      state listen-for-server
    ==>
    +aural-location>
      isa      audio-event
      location SERVER
    =goal>
    state focus-on-server-message
  )

  (p focus-on-server-message
    =goal>
      state focus-on-server-message
    =aural-location>
      isa      audio-event
      location SERVER
    ?aural>
        state    free
    ==>
    +aural>
      isa      sound
      event    =aural-location
    =goal>
        state process-server-message
  )

  (p process-server-message
    =goal>
      state process-server-message
    =aural>
      isa      sound
      content  =message
    ?imaginal>
      state    free
    ==>
    +imaginal>
      isa     working_memory
      player_type    =message
    =goal>
      state query-next-step
    !output! ("I'm playin as  ~a~%" =message) ;;Printing to the ACT-R console
  )

  ;; Query over RPC (Remore Procedure Call) to the Python path planner for the next step
  (p ask-python-for-next-step
    =goal>
      state query-next-step
    =imaginal>
      isa     working_memory
      player_type    "disc"
    ?manual> ;; Disc wait for key release before asking for next step
     state free
    ==>
    !bind! =response (call-act-r-command "python-next-step" "disc")
    !bind! =step-value (if (listp =response) (first =response) =response)
    !bind! =step-text (string-upcase (string-trim "'" (format nil "~a" =step-value)))
    !bind! =step (intern =step-text)
    =goal>
      state map-to-key-press
      nextstep =step
    !output! ("Command from planner:  ~a~%" =step) ;;Printing to the ACT-R console
  )

  ;; Query over RPC (Remore Procedure Call) to the Python path planner for the next step
  (p ask-python-for-next-step-rect
    =goal>
      state query-next-step
    =imaginal>
      isa     working_memory
      player_type    "rect"
    ==>
    !bind! =response (call-act-r-command "python-next-step" "rect")
    !bind! =step-value (if (listp =response) (first =response) =response)
    !bind! =step-text (string-upcase (string-trim "'" (format nil "~a" =step-value)))
    !bind! =step (intern =step-text)
    =goal>
      state map-to-key-press
      nextstep =step
    !output! ("Command from planner:  ~a~%" =step) ;;Printing to the ACT-R console
  )

  (p map-to-key-press
    =goal>
      state map-to-key-press
      nextstep =step
      - nextstep NONE
    ==>
    +retrieval>
      isa control
      intention =step
    =goal>
      state press-key
  )

  (p skip-key
    =goal>
      state map-to-key-press
      nextstep NONE
    ==>
    =goal>
      state query-next-step
      nextstep nil
  )

  (p press-key
    =goal>
      state press-key
    =retrieval>
      key =button
      - key NONE
    ?manual>
     state free
    ==>
    =goal>
      state query-next-step
      nextstep nil
    +manual>
      cmd press-key
      key =button
  )
)